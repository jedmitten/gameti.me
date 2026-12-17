// Robust clipboard copy shared across pages.
// The async Clipboard API only works in a secure context (https or localhost)
// and can be blocked by permissions; fall back to a hidden-textarea execCommand
// so "Copy" still works over a LAN IP, older browsers, or when blocked.
window.copyText = async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (e) {
    // fall through to the execCommand path
  }

  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-9999px';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, text.length);
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch (e) {
    return false;
  }
};

// Time labels shared across pages. Slots are half hours since midnight; slot 48
// is the midnight that ends the day, so hours wrap ("12am", not "12pm").
window.formatHour = function formatHour(h) {
  h = ((h % 24) + 24) % 24;
  if (h === 0) return '12am';
  if (h < 12) return h + 'am';
  if (h === 12) return '12pm';
  return (h - 12) + 'pm';
};

window.formatSlot = function formatSlot(slot) {
  const label = formatHour(Math.floor(slot / 2));
  return slot % 2 ? `${label.slice(0, -2)}:30${label.slice(-2)}` : label;
};
