/* 按钮涟漪扩散效果 */
export function triggerRipple(event) {
  const btn = event.currentTarget;
  if (!btn) return;
  const rect = btn.getBoundingClientRect();
  const ripple = document.createElement('span');
  const size = Math.max(rect.width, rect.height);
  ripple.className = 'ripple-effect';
  ripple.style.width = ripple.style.height = `${size}px`;
  ripple.style.left = `${event.clientX - rect.left - size / 2}px`;
  ripple.style.top = `${event.clientY - rect.top - size / 2}px`;
  btn.classList.add('btn-ripple');
  btn.appendChild(ripple);
  setTimeout(() => ripple.remove(), 650);
}
