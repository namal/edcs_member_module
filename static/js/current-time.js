(() => {
  const clocks = document.querySelectorAll('[data-current-time]');
  if (!clocks.length) return;

  const formatter = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Colombo',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: true,
  });
  const update = () => {
    const now = new Date();
    clocks.forEach((clock) => {
      clock.textContent = formatter.format(now).toUpperCase();
      clock.dateTime = now.toISOString();
    });
  };

  update();
  setInterval(update, 1000);
})();
