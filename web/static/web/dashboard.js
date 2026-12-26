/* Draws the dashboard charts. The numbers are in the page, as JSON. */
(function () {
  "use strict";
  const INK = "#222b33", SOFT = "#5c6873", GRID = "#e3e9ef";
  const COLORS = {
    "Campus A": "#257de0", "Campus B": "#f47230",
    "Open problems": "#6a4ce2",
    "New": "#00b894", "Updated": "#f2a600", "Deleted": "#ee7fac",
  };

  Chart.defaults.font.family = '"Segoe UI", system-ui, sans-serif';
  Chart.defaults.font.size = 13;
  Chart.defaults.color = SOFT;
  Chart.defaults.maintainAspectRatio = false;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) Chart.defaults.animation = false;

  // Write the value at the end of each bar.
  const valueLabels = {
    id: "valueLabels",
    afterDatasetsDraw(chart) {
      const { ctx } = chart, flat = chart.options.indexAxis === "y";
      ctx.save();
      ctx.fillStyle = INK;
      ctx.font = '600 12px "Segoe UI", system-ui, sans-serif';
      ctx.textAlign = flat ? "left" : "center";
      ctx.textBaseline = flat ? "middle" : "bottom";
      chart.data.datasets.forEach((dataset, index) => {
        if (!chart.isDatasetVisible(index)) return;
        chart.getDatasetMeta(index).data.forEach((bar, i) => {
          ctx.fillText(dataset.data[i].toLocaleString("en"), bar.x + (flat ? 6 : 0), bar.y - (flat ? 0 : 4));
        });
      });
      ctx.restore();
    },
  };

  // Write the total above each stack, so a very small sync can also be read.
  const totalLabels = {
    id: "totalLabels",
    afterDatasetsDraw(chart) {
      const { ctx, scales } = chart;
      ctx.save();
      ctx.fillStyle = INK;
      ctx.font = '600 12px "Segoe UI", system-ui, sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      chart.data.labels.forEach((_, i) => {
        let total = 0, top = scales.y.getPixelForValue(0);
        chart.data.datasets.forEach((dataset, index) => {
          if (!dataset.data[i] || !chart.isDatasetVisible(index)) return;
          total += dataset.data[i];
          top = Math.min(top, chart.getDatasetMeta(index).data[i].y);
        });
        ctx.fillText(total.toLocaleString("en"), scales.x.getPixelForValue(i), top - 4);
      });
      ctx.restore();
    },
  };

  function draw(name, { flat = false, stacked = false } = {}) {
    const canvas = document.getElementById(name + "-chart");
    if (!canvas) return; // there is no data yet
    const data = JSON.parse(document.getElementById(name + "-data").textContent);
    const value = {
      stacked, beginAtZero: true, grace: "8%",
      ticks: { precision: 0 }, grid: { color: GRID }, border: { display: false },
    };
    const category = { stacked, grid: { display: false }, border: { color: "#c9d6e2" } };
    new Chart(canvas, {
      type: "bar",
      data: {
        labels: data.labels,
        datasets: data.series.map((series) => ({
          label: series.name, backgroundColor: COLORS[series.name],
          // In a stack, no value means no bar. Small values still get a bar that can be seen.
          data: stacked ? series.values.map((number) => number || null) : series.values,
          minBarLength: stacked ? 5 : 0,
          // Keep the two campuses next to each other on a wide screen.
          categoryPercentage: data.series.length > 1 && !stacked && canvas.parentElement.clientWidth > 700 ? 0.27 : 0.8,
          maxBarThickness: 24, borderRadius: stacked ? 0 : 4,
          // A thin white line keeps the parts of a stack apart.
          borderColor: "#fff", borderWidth: stacked ? { top: 2 } : 0, borderSkipped: stacked ? false : "start",
        })),
      },
      options: {
        indexAxis: flat ? "y" : "x",
        interaction: { mode: "index", intersect: false, axis: flat ? "y" : "x" },
        scales: flat ? { x: value, y: category } : { x: category, y: value },
        plugins: {
          legend: {
            display: data.series.length > 1, align: "start",
            labels: { boxWidth: 12, boxHeight: 12, color: INK },
          },
        },
      },
      plugins: [stacked ? totalLabels : valueLabels],
    });
  }

  draw("records");
  draw("problems", { flat: true });
  draw("changes", { stacked: true });
})();
