"""The two-way sync between the Campus A and Campus B databases.

Steps for each kind of record (department first, enrollment last):
  1. Extract      read new and changed records from both databases
  2. Match        find records that exist in both campuses but are not linked yet
  3. Resolve      if both sides changed, keep the newest change
  4. Map, clean and validate   apply the rules saved in field_mapping
  5. Load and log write to the other database and save what happened

Running it again is always safe: a record that is already in sync is not changed.
"""
from collections import defaultdict
from datetime import timedelta, timezone as dt_timezone

from django.apps import apps
from django.db import DatabaseError, IntegrityError, connections
from pymongo import UpdateOne
from pymongo.errors import BulkWriteError, DuplicateKeyError
from rapidfuzz import fuzz

from config.base import now_ms

from .mappings import save_first_settings
from .models import DataQualityError, FieldMapping, RecordLink, SourceSystem, SyncRun
from .rules import RULES, RuleError, is_blank

# Parents first, because children point to them.
ENTITIES = ["department", "instructor", "course", "student", "enrollment"]
APPS = {"A": "campus_a", "B": "campus_b"}
ALIASES = {"A": "default", "B": "campus_b"}
OTHER = {"A": "B", "B": "A"}

SAME_PERSON = 85  # name score (0-100) that links two students automatically
MAYBE_SAME_PERSON = 70  # from here up to 85, a person must check
STOPPED_AFTER = timedelta(minutes=15)  # a sync still "running" after this has crashed


class SyncAlreadyRunning(Exception):
    pass


class Rejected(Exception):
    def __init__(self, problems):
        self.problems = problems  # list of (field, raw value, reason)


def naive_utc(value):
    """MongoDB returns UTC times without a time zone. Use the same form everywhere."""
    if value is not None and value.tzinfo:
        return value.astimezone(dt_timezone.utc).replace(tzinfo=None)
    return value


def get_path(doc, path):
    for part in path.split("."):
        doc = (doc or {}).get(part)
    return doc


def set_path(doc, path, value):
    *parents, last = path.split(".")
    for part in parents:
        if not doc.get(part):
            doc[part] = {}
        doc = doc[part]
    doc[last] = value


class Rule:
    """One field_mapping record, ready to use in both directions."""

    def __init__(self, mapping, engine):
        self.fields = {
            "A": [name.strip() for name in mapping.field_a.split("+")],
            "B": [name.strip() for name in mapping.field_b.split("+")],
        }
        self.rule = RULES[mapping.transform_rule](mapping.params)
        self.reference = mapping.params.get("entity") if mapping.transform_rule == "reference" else None
        self.required = mapping.is_required
        self.engine = engine

    def read(self, doc, side):
        return [get_path(doc, path) for path in self.fields[side]]

    def blank(self, doc, side):
        return all(is_blank(value) for value in self.read(doc, side))

    def convert(self, doc, side):
        """Read the values of one campus and return them in the other campus's format."""
        values = self.read(doc, side)
        if all(is_blank(value) for value in values):
            if self.required:
                raise RuleError("This field is required, but it is empty.")
            return [self.engine.empty_value(OTHER[side], path) for path in self.fields[OTHER[side]]]
        if self.reference:
            return [self.engine.other_id(self.reference, side, values[0])]
        return self.rule.to_b(values) if side == "A" else self.rule.to_a(values)

    def same(self, doc_a, doc_b):
        """True if both records already mean the same thing in this field."""
        if self.blank(doc_a, "A") and self.blank(doc_b, "B"):
            return True
        for doc, side, target in ((doc_a, "A", doc_b), (doc_b, "B", doc_a)):
            try:
                if self.convert(doc, side) == self.read(target, OTHER[side]):
                    return True
            except RuleError:
                pass
        return False


class SyncEngine:
    def __init__(self, trigger="manual", dry_run=False):
        self.trigger = trigger
        self.dry_run = dry_run
        self.counts = {
            "read_a": 0, "read_b": 0,
            "new_in_a": 0, "new_in_b": 0,
            "updated_in_a": 0, "updated_in_b": 0,
            "deleted_in_a": 0, "deleted_in_b": 0,
            "rejected_a": 0, "rejected_b": 0,
            "linked": 0, "students_linked": 0, "to_check": 0, "conflicts": 0,
        }
        self.changes = []
        self.conflicts = []
        self.problems = []
        self.links = {entity: {"A": {}, "B": {}} for entity in ENTITIES}
        self.deleted = {entity: {"A": set(), "B": set()} for entity in ENTITIES}
        self.labels = defaultdict(dict)
        self.collections = {
            (side, entity): connections[ALIASES[side]].get_collection(
                apps.get_model(APPS[side], entity)._meta.db_table
            )
            for side in APPS for entity in ENTITIES
        }

    # ---------------------------------------------------------------- run

    def run(self):
        # Check both databases first, so a stopped server gives a clear error early.
        for alias in ALIASES.values():
            connections[alias].database.command("ping")
        save_first_settings()
        self.started_at = now_ms()
        self.sources = {source.campus: source for source in SourceSystem.objects.all()}
        self.sync_run = None if self.dry_run else self._start_run()
        try:
            for entity in ENTITIES:
                self._sync_entity(entity)
            if not self.dry_run:
                self._finish_run()
        except BaseException as exc:
            # Also covers Ctrl+C. last_sync_at stays the same, so the next sync
            # reads the same records again.
            if self.sync_run:
                self._save_run("failed", f"{type(exc).__name__}: {exc}"[:500])
            raise
        return self

    def _start_run(self):
        SyncRun.objects.filter(
            status="running", started_at__lt=self.started_at - STOPPED_AFTER
        ).update(status="failed", message="The sync stopped before it was finished.")
        try:
            return SyncRun.objects.create(
                trigger=self.trigger, started_at=self.started_at, status="running"
            )
        except (IntegrityError, DuplicateKeyError):
            raise SyncAlreadyRunning(
                "Another sync is running now. Wait for it to finish. If it was stopped "
                "by force, you can sync again 15 minutes after it started."
            ) from None

    def _save_run(self, status, message=""):
        run = self.sync_run
        run.status, run.message, run.finished_at = status, message, now_ms()
        run.counts, run.changes, run.conflicts = self.counts, self.changes, self.conflicts
        run.save()

    def _finish_run(self):
        self._save_problems()
        for source in self.sources.values():
            source.last_sync_at = self.started_at
            source.save()
        self._save_run("completed")

    def _save_problems(self):
        """Save new problems and close the old ones that are now fixed."""
        old = {
            (p.source_id, p.entity, p.record_id, p.other_id, p.field_name): p
            for p in DataQualityError.objects.filter(status="open")
        }
        for problem in self.problems:
            side = problem.pop("side")
            key = (self.sources[side].pk, problem["entity"], problem["record_id"],
                   problem["other_id"], problem["field_name"])
            row = old.pop(key, None) or DataQualityError(source=self.sources[side])
            for name, value in problem.items():
                setattr(row, name, value)
            row.run = self.sync_run
            row.save()
        # Every open problem is checked in every sync, so the ones left are fixed.
        DataQualityError.objects.filter(pk__in=[p.pk for p in old.values()]).update(status="fixed")

    # ------------------------------------------------------------ helpers

    def other_id(self, entity, side, record_id):
        """Change the ID of a parent record to its ID in the other campus."""
        if record_id in self.deleted[entity][side]:
            raise RuleError(f"It points to a deleted {entity}.")
        try:
            return self.links[entity][side][record_id]
        except KeyError:
            raise RuleError(
                f"It points to a {entity} that does not exist or was not synced."
            ) from None

    def empty_value(self, side, path):
        if path.endswith("_id") or (side == "A" and path == "grade"):
            return None
        return ""

    def label(self, entity, side, doc):
        """A short name that people can read."""
        if entity == "enrollment":
            student = self.labels["student", side].get(doc.get("student_id"), "unknown student")
            course = self.labels["course", side].get(doc.get("course_id"), "unknown course")
            return f"{student} / {course} / {doc.get('semester', '')}"
        if entity == "department":
            return str(doc.get("dept_code") or doc.get("code") or doc["_id"])
        if entity == "course":
            return str(doc.get("course_code") or doc.get("code") or doc["_id"])
        return self.person(doc, side) or str(doc["_id"])

    @staticmethod
    def person(doc, side):
        if side == "B":
            return " ".join((doc.get("full_name") or "").split())
        return " ".join(f"{doc.get('first_name') or ''} {doc.get('last_name') or ''}".split())

    def _problem(self, entity, side, doc, field, raw, reason, kind="rejected", other_id=None):
        self.problems.append({
            "side": side, "entity": entity, "record_id": doc["_id"], "other_id": other_id,
            "label": self.label(entity, side, doc)[:300], "error_type": kind,
            "field_name": field, "raw_value": "" if raw is None else str(raw), "reason": reason,
        })

    def _reject(self, entity, side, doc, problems):
        self.counts[f"rejected_{side.lower()}"] += 1
        for field, raw, reason in problems:
            self._problem(entity, side, doc, field, raw, reason)

    def _change(self, entity, action, side, doc, target_id):
        """Log one change: which record was copied, and from which campus."""
        to = OTHER[side]
        self.counts[f"{action}_in_{to.lower()}"] += 1
        self.changes.append({
            "entity": entity, "action": action, "from": side, "to": to,
            "label": self.label(entity, side, doc),
            "source_id": str(doc["_id"]), "target_id": str(target_id),
        })

    # --------------------------------------------------------- one entity

    def _sync_entity(self, entity):
        self.rules = [Rule(m, self) for m in FieldMapping.objects.filter(entity=entity)]
        links = {link.id_in_a: link for link in RecordLink.objects.filter(entity=entity)}
        for link in links.values():
            self._remember_link(entity, link)
        self._load_labels(entity)

        pairs, single = self._extract(entity, links)
        matched, held = self._match(entity, single["A"], single["B"])
        pairs += matched
        for doc_a, doc_b, link in pairs:
            self._sync_pair(entity, doc_a, doc_b, link)

        used = {doc["_id"] for a, b, _ in matched for doc in (a, b)} | held
        for side in ("A", "B"):
            self._copy_new(entity, side, [d for d in single[side] if d["_id"] not in used])
            self.deleted[entity][side] |= set(
                self.collections[side, entity].distinct("_id", {"is_deleted": True})
            )

    def _remember_link(self, entity, link):
        self.links[entity]["A"][link.id_in_a] = link.id_in_b
        self.links[entity]["B"][link.id_in_b] = link.id_in_a

    def _load_labels(self, entity):
        if entity in ("student", "course"):
            for side in ("A", "B"):
                self.labels[entity, side] = {
                    doc["_id"]: self.label(entity, side, doc)
                    for doc in self.collections[side, entity].find()
                }

    def _extract(self, entity, links):
        """Return linked pairs that need a check, and records that have no link yet."""
        by_b = {link.id_in_b: link for link in links.values()}
        wanted = {link.pk: link for link in links.values() if link.last_synced_at is None}
        single = {}
        read = {"A": set(), "B": set()}
        for side, index in (("A", links), ("B", by_b)):
            collection = self.collections[side, entity]
            # Records changed since the last sync, plus records rejected before.
            conditions = [{"_id": {"$in": list(DataQualityError.objects.filter(
                status="open", entity=entity, source=self.sources[side]
            ).values_list("record_id", flat=True))}}]
            since = naive_utc(self.sources[side].last_sync_at)
            conditions.append({"updated_at": {"$gte": since}} if since else {})
            for doc in collection.find({"$or": conditions}, {"_id": 1}):
                read[side].add(doc["_id"])
                if doc["_id"] in index:
                    link = index[doc["_id"]]
                    wanted[link.pk] = link
            single[side] = list(collection.find(
                {"_id": {"$nin": list(index)}, "is_deleted": {"$ne": True}}
            ).sort("_id"))
            read[side] |= {doc["_id"] for doc in single[side]}
            self.counts[f"read_{side.lower()}"] += len(read[side])

        docs = {
            side: {doc["_id"]: doc for doc in self.collections[side, entity].find(
                {"_id": {"$in": [getattr(link, f"id_in_{side.lower()}") for link in wanted.values()]}}
            )}
            for side in ("A", "B")
        }
        pairs = [(docs["A"].get(link.id_in_a), docs["B"].get(link.id_in_b), link)
                 for link in wanted.values()]
        return [pair for pair in pairs if pair[0] and pair[1]], single

    # -------------------------------------------------------------- match

    def _match(self, entity, docs_a, docs_b):
        """Find records that exist in both campuses. Returns (pairs, held IDs)."""
        pairs, used = [], set()

        def link(doc_a, doc_b, score):
            used.update((doc_a["_id"], doc_b["_id"]))
            pairs.append((doc_a, doc_b, RecordLink(
                entity=entity, id_in_a=doc_a["_id"], id_in_b=doc_b["_id"],
                match_score=round(score, 1),
            )))

        # A new copy gets the same ID as the original. If a sync stopped after the
        # copy but before the link, this finds the pair again.
        by_id = {doc["_id"]: doc for doc in docs_b}
        for doc in docs_a:
            if doc["_id"] in by_id:
                link(doc, by_id[doc["_id"]], 100)

        left_a = [doc for doc in docs_a if doc["_id"] not in used]
        left_b = [doc for doc in docs_b if doc["_id"] not in used]
        if entity == "student":
            return pairs, self._match_students(left_a, left_b, link, used)

        keys_b = {}
        for doc in left_b:
            key = self._key(entity, "B", doc)
            if key:
                keys_b.setdefault(key, doc)
        for doc in left_a:
            other = keys_b.pop(self._key(entity, "A", doc), None)
            if other:
                link(doc, other, 100)
        return pairs, set()

    def _key(self, entity, side, doc):
        """The value that shows two records are the same, in Campus B format."""
        if entity == "instructor":
            return (doc.get("email") or "").strip().lower() or None
        if entity == "enrollment":
            student, course = doc.get("student_id"), doc.get("course_id")
            if side == "A":
                student = self.links["student"]["A"].get(student)
                course = self.links["course"]["A"].get(course)
            semester = (doc.get("semester") or "").strip().lower()
            return (student, course, semester) if student and course and semester else None
        code_rule = self.rules[0]  # department and course start with their code
        try:
            value = code_rule.convert(doc, "A")[0] if side == "A" else code_rule.read(doc, "B")[0]
        except RuleError:
            return None
        return (value or "").strip().upper() or None

    def _match_students(self, docs_a, docs_b, link, used):
        """Same birth date + similar name = same person. Unclear cases go to a person."""
        birth_rule = next(rule for rule in self.rules if rule.fields["A"] == ["birth_date"])

        def birth_date(doc, side):
            try:  # YYYY-MM-DD for both campuses
                in_a = birth_rule.convert(doc, side) if side == "B" else None
                return birth_rule.convert({"birth_date": in_a[0]} if in_a else doc, "A")[0]
            except RuleError:
                return None

        different = set(DataQualityError.objects.filter(
            status="different"
        ).values_list("record_id", "other_id"))
        people_b = [(doc, self.person(doc, "B").lower(), birth_date(doc, "B")) for doc in docs_b]
        candidates = []
        for doc_a in docs_a:
            name_a, birth_a = self.person(doc_a, "A").lower(), birth_date(doc_a, "A")
            for doc_b, name_b, birth_b in people_b:
                if not name_a or not name_b or (doc_a["_id"], doc_b["_id"]) in different:
                    continue
                score = fuzz.token_sort_ratio(name_a, name_b)
                if birth_a and birth_b:
                    if birth_a == birth_b and score >= MAYBE_SAME_PERSON:
                        candidates.append((score, doc_a, doc_b, score >= SAME_PERSON))
                elif score >= SAME_PERSON:  # one birth date is missing or wrong
                    candidates.append((score, doc_a, doc_b, False))

        candidates.sort(key=lambda item: -item[0])
        for score, doc_a, doc_b, certain in candidates:
            if certain and doc_a["_id"] not in used and doc_b["_id"] not in used:
                link(doc_a, doc_b, score)
        held = set()
        for score, doc_a, doc_b, certain in candidates:
            if doc_a["_id"] in used or doc_b["_id"] in used:
                continue
            held.update((doc_a["_id"], doc_b["_id"]))
            self.counts["to_check"] += 1
            self._problem(
                "student", "A", doc_a, "name + birth_date", self.person(doc_b, "B"),
                f"This may be the same person as {self.person(doc_b, 'B')} in Campus B "
                f"(name score {score:.0f} of 100). A person must decide.",
                kind="possible_duplicate", other_id=doc_b["_id"],
            )
        return held

    # ------------------------------------------------------------ resolve

    def _sync_pair(self, entity, doc_a, doc_b, link):
        docs = {"A": doc_a, "B": doc_b}
        first_time = link.last_synced_at is None
        deleted = {side: bool(doc.get("is_deleted")) for side, doc in docs.items()}
        same = deleted["A"] == deleted["B"] and (
            deleted["A"] or all(rule.same(doc_a, doc_b) for rule in self.rules)
        )
        # The newest change wins. On equal times, Campus A wins.
        win = "A" if doc_a["updated_at"] >= doc_b["updated_at"] else "B"
        lose = OTHER[win]
        winner, loser = docs[win], docs[lose]

        if same:
            if winner["updated_at"] != loser["updated_at"]:
                self._write(lose, entity, loser, {"updated_at": winner["updated_at"]})
            self._save_link(entity, link)
            return

        last = naive_utc(link.last_synced_at)
        both_changed = last and all(doc["updated_at"] >= last for doc in docs.values())

        fill = {}
        if deleted[win]:
            new_values, action = {"is_deleted": True}, "deleted"
        else:
            try:
                new_values, fill = self._convert(win, winner, loser, fill_blanks=first_time)
            except Rejected as exc:
                self._reject(entity, win, winner, exc.problems)
                return
            new_values["is_deleted"], action = False, "updated"

        changed = {key: value for key, value in new_values.items() if loser.get(key) != value}
        new_values["updated_at"] = winner["updated_at"]
        try:
            if not self._write(lose, entity, loser, new_values):
                return  # someone edited it during the sync: the next sync handles it
        except DuplicateKeyError as exc:
            self._reject(entity, win, winner, [self._duplicate(entity, lose, exc.details, winner)])
            return
        if fill:
            self._write(win, entity, winner, fill)

        if both_changed:
            self.counts["conflicts"] += 1
            self.conflicts.append({
                "entity": entity, "label": self.label(entity, win, winner),
                "winner": win, "loser": lose,
                "id_in_a": str(doc_a["_id"]), "id_in_b": str(doc_b["_id"]),
                "old_values": {key: self._text(loser.get(key)) for key in changed},
                "new_values": {key: self._text(value) for key, value in changed.items()},
            })
        if changed:
            self._change(entity, action, win, winner, loser["_id"])
        self._save_link(entity, link)

    @staticmethod
    def _text(value):
        if isinstance(value, dict):
            return ", ".join(f"{key}: {item}" for key, item in value.items() if item)
        return "" if value is None else str(value)

    # ------------------------------------------------ map, clean, validate

    def _convert(self, side, source, target=None, fill_blanks=False):
        """Change a record to the other campus's format.

        Returns (values for the other campus, blanks to fill in the source).
        Raises Rejected with every problem that was found.
        """
        to = OTHER[side]
        result, fill, problems = {}, {}, []
        # Keep embedded data that has no mapping rule.
        for key, value in (target or {}).items():
            if isinstance(value, dict):
                result[key] = dict(value)
        for rule in self.rules:
            try:
                if (fill_blanks and target and rule.blank(source, side)
                        and not rule.blank(target, to)):
                    # First time these two records meet: do not lose information.
                    for path, value in zip(rule.fields[side], rule.convert(target, to)):
                        if "." in path and path.split(".")[0] not in fill:
                            fill[path.split(".")[0]] = dict(source.get(path.split(".")[0]) or {})
                        set_path(fill, path, value)
                    values = rule.read(target, to)
                else:
                    values = rule.convert(source, side)
                    if target and self._already_equal(rule, target, to, source):
                        values = rule.read(target, to)
                for path, value in zip(rule.fields[to], values):
                    set_path(result, path, value)
            except RuleError as exc:
                raw = " ".join(str(v) for v in rule.read(source, side) if v is not None)
                problems.append((" + ".join(rule.fields[side]), raw, str(exc)))
        if problems:
            raise Rejected(problems)
        return result, fill

    @staticmethod
    def _already_equal(rule, target, to, source):
        """Keep the other campus's own way of writing if the meaning is equal.

        Example: "Mary Ann" + "Smith" stays split like this in Campus A.
        """
        docs = {to: target, OTHER[to]: source}
        return not rule.blank(target, to) and rule.same(docs["A"], docs["B"])

    # -------------------------------------------------------- load and log

    def _write(self, side, entity, doc, values):
        """Update one record, but only if nobody changed it after we read it."""
        if self.dry_run:
            return True
        result = self.collections[side, entity].update_one(
            {"_id": doc["_id"], "updated_at": doc["updated_at"]}, {"$set": values}
        )
        return result.matched_count == 1

    def _save_link(self, entity, link):
        is_new = link._state.adding
        if is_new:
            self.counts["linked"] += 1
            if entity == "student":
                self.counts["students_linked"] += 1
        self._remember_link(entity, link)
        if not self.dry_run:
            link.last_synced_at = self.started_at
            link.save()

    def _copy_new(self, entity, side, docs):
        """Copy records that exist in only one campus."""
        to = OTHER[side]
        ready = []
        for doc in docs:
            try:
                values, _ = self._convert(side, doc)
            except Rejected as exc:
                self._reject(entity, side, doc, exc.problems)
                continue
            values.update(is_deleted=False, updated_at=doc["updated_at"])
            ready.append((doc, values))

        failed = {}
        if ready and not self.dry_run:
            operations = [
                UpdateOne({"_id": doc["_id"]}, {"$set": values}, upsert=True)
                for doc, values in ready
            ]
            try:
                self.collections[to, entity].bulk_write(operations, ordered=False)
            except BulkWriteError as exc:
                for error in exc.details["writeErrors"]:
                    if error["code"] != 11000:
                        raise DatabaseError(error["errmsg"]) from exc
                    failed[error["index"]] = error

        new_links = []
        for index, (doc, _) in enumerate(ready):
            if index in failed:
                self._reject(entity, side, doc, [self._duplicate(entity, to, failed[index], doc)])
                continue
            link = RecordLink(entity=entity, id_in_a=doc["_id"], id_in_b=doc["_id"],
                              last_synced_at=self.started_at)
            new_links.append(link)
            self._remember_link(entity, link)
            if entity in ("student", "course"):
                self.labels[entity, to][doc["_id"]] = self.label(entity, side, doc)
            self._change(entity, "new", side, doc, doc["_id"])
        if new_links and not self.dry_run:
            RecordLink.objects.bulk_create(new_links)

    def _duplicate(self, entity, side, error, doc):
        fields = ", ".join((error or {}).get("keyPattern") or ["value"])
        raw = ", ".join((str(v) for v in ((error or {}).get("keyValue") or {}).values()))
        return (fields, raw, f"Another {entity} in Campus {side} already uses this value.")
