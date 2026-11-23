document.addEventListener('DOMContentLoaded', () => {
  if (!window.Chart) return;
  const colors = ['#287258', '#bd4435', '#95641c', '#778796'];
  for (const frame of document.querySelectorAll('[data-chart]')) {
    const {kind, labels, series} = JSON.parse(frame.dataset.chart);
    const line = kind === 'line';
    const scatter = kind === 'scatter';
    const horizontal = kind === 'topics' || kind === 'channels';
    const stacked = kind === 'channels';
    const datasets = series.map(([label, data], index) => ({
      label, data, backgroundColor: kind === 'volume' ? '#bb502c' : colors[index],
      borderColor: colors[index], pointRadius: scatter ? 6 : 3,
      borderDash: line && index === 1 ? [6, 3] : line && index === 2 ? [2, 3] : [],
      borderRadius: stacked ? 0 : 4, maxBarThickness: 28
    }));
    frame.hidden = false;
    try {
      new Chart(frame.querySelector('canvas'), {
        type: line ? 'line' : scatter ? 'scatter' : 'bar', data: {labels, datasets},
        options: {
          locale: 'pt-BR', responsive: true, maintainAspectRatio: false, animation: false,
          indexAxis: horizontal ? 'y' : 'x',
          scales: {
            x: scatter ? {beginAtZero: true, title: {display: true, text: 'Pontuação'}} : horizontal ? {stacked, beginAtZero: true, ticks: {precision: 0}} :
              {grid: {display: false}, ticks: {maxTicksLimit: 7, maxRotation: 0}},
            y: horizontal ? {stacked, grid: {display: false}, ticks: {autoSkip: false,
              callback(value) {
                const label = this.getLabelForValue(value);
                return label.length > 19 ? label.slice(0, 18) + '…' : label;
              }}} : {beginAtZero: true, max: line ? 100 : undefined, title: {display: scatter || line, text: line ? 'Notícias (%)' : 'Comentários'}, ticks: {precision: 0}}
          },
          plugins: {tooltip: {callbacks: scatter ? {label: item => [item.raw.title, item.raw.x + " pontos · " + item.raw.y + " comentários"]} : {}}, legend: {display: stacked || line, position: 'bottom', labels: {boxWidth: 12}}}
        }
      });
      frame.nextElementSibling.open = false;
    } catch {
      frame.hidden = true;
    }
  }
});
