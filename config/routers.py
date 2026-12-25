class CampusRouter:
    """Send Campus B models to the Campus B database, and all others to Campus A."""

    def _alias(self, app_label):
        return "campus_b" if app_label == "campus_b" else "default"

    def db_for_read(self, model, **hints):
        return self._alias(model._meta.app_label)

    db_for_write = db_for_read

    def allow_relation(self, obj1, obj2, **hints):
        return self._alias(obj1._meta.app_label) == self._alias(obj2._meta.app_label)

    def allow_migrate(self, db, app_label, **hints):
        return db == self._alias(app_label)
