(() => {
  const snow = document.createElement('div');
  snow.className = 'december-snowfall';
  snow.setAttribute('aria-hidden', 'true');

  const count = window.matchMedia('(max-width: 640px)').matches ? 18 : 36;
  for (let index = 0; index < count; index += 1) {
    const flake = document.createElement('span');
    flake.className = 'december-snowflake';
    flake.textContent = '❄';
    flake.style.left = `${Math.random() * 100}%`;
    flake.style.fontSize = `${10 + Math.random() * 10}px`;
    flake.style.opacity = String(0.25 + Math.random() * 0.4);
    flake.style.animationDuration = `${12 + Math.random() * 14}s`;
    flake.style.animationDelay = `${-Math.random() * 26}s`;
    flake.style.setProperty('--snow-drift', `${Math.random() * 100 - 50}px`);
    snow.appendChild(flake);
  }

  document.body.appendChild(snow);
})();
