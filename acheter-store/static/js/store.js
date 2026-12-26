// ── Cart (localStorage) ───────────────────────────────────────────────────────
function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, ch => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}
const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
function getCart() {
  try { return JSON.parse(localStorage.getItem('acheter_cart') || '[]'); } catch { return []; }
}
function saveCart(cart) {
  localStorage.setItem('acheter_cart', JSON.stringify(cart));
  updateCartUI();
}
function clearCart() {
  localStorage.removeItem('acheter_cart');
  updateCartUI();
}

function addToCart(id, name, price, img, showToastMsg = true) {
  const cart = getCart();
  const existing = cart.find(i => i.id === id);
  if (existing) { existing.qty++; }
  else { cart.push({ id, name, price: parseFloat(price), img, qty: 1 }); }
  saveCart(cart);
  if (showToastMsg) showToast(`${name} added to cart`);
}

function removeFromCart(id) {
  saveCart(getCart().filter(i => i.id !== id));
}

function changeQtyInCart(id, delta) {
  const cart = getCart();
  const item = cart.find(i => i.id === id);
  if (!item) return;
  item.qty = Math.max(1, item.qty + delta);
  saveCart(cart);
}

// ── Cart UI ───────────────────────────────────────────────────────────────────
function updateCartUI() {
  const cart = getCart();
  const total = cart.reduce((s, i) => s + i.qty, 0);
  const subtotal = cart.reduce((s, i) => s + i.price * i.qty, 0);

  document.querySelectorAll('#cartCount').forEach(el => el.textContent = total);
  document.querySelectorAll('#drawerCount').forEach(el => el.textContent = total);

  const cartItems = document.getElementById('cartItems');
  const cartSubtotal = document.getElementById('cartSubtotal');
  const cartTotal = document.getElementById('cartTotal');
  const checkoutBtn = document.getElementById('checkoutBtn');

  if (cartSubtotal) cartSubtotal.textContent = usd.format(subtotal);
  if (cartTotal)    cartTotal.textContent    = usd.format(subtotal);
  if (checkoutBtn) {
    checkoutBtn.style.pointerEvents = cart.length ? 'all' : 'none';
    checkoutBtn.style.opacity = cart.length ? '1' : '0.4';
  }

  const cartFooter = document.getElementById('cartFooter');
  if (cartFooter) cartFooter.style.display = cart.length ? 'block' : 'none';

  if (!cartItems) return;
  // The list is rebuilt below, so remember which button had keyboard focus
  const hadFocus = cartItems.contains(document.activeElement);
  const focusKey = document.activeElement?.dataset?.key;
  if (!cart.length) {
    cartItems.innerHTML = `<div class="cart-empty">Your cart is empty.</div>`;
    if (hadFocus) document.getElementById('cartClose').focus();
    return;
  }
  cartItems.innerHTML = cart.map(item => `
    <div class="cart-item">
      <div class="cart-item-img">
        ${item.img ? `<img src="${escapeHtml(item.img)}" alt="" width="72" height="72"/>` : ''}
      </div>
      <div class="cart-item-info">
        <div class="cart-item-name">${escapeHtml(item.name)}</div>
        <div class="cart-item-price">${usd.format(item.price)} each</div>
        <div class="cart-item-controls">
          <div class="cart-item-qty">
            <button type="button" data-key="minus-${item.id}" aria-label="Decrease quantity of ${escapeHtml(item.name)}" onclick="changeQtyInCart(${item.id},-1)">−</button>
            <span>${item.qty}</span>
            <button type="button" data-key="plus-${item.id}" aria-label="Increase quantity of ${escapeHtml(item.name)}" onclick="changeQtyInCart(${item.id},1)">+</button>
          </div>
          <button type="button" class="cart-item-remove" aria-label="Remove ${escapeHtml(item.name)}" onclick="removeFromCart(${item.id})">Remove          </button>
          <span style="margin-left:auto;font-weight:600;font-size:13.5px">${usd.format(item.price * item.qty)}</span>
        </div>
      </div>
    </div>
  `).join('');
  if (hadFocus) (cartItems.querySelector(`[data-key="${focusKey}"]`) || document.getElementById('cartClose')).focus();
}

// ── Cart drawer ───────────────────────────────────────────────────────────────
function toggleCart() {
  const overlay = document.getElementById('cartOverlay');
  const drawer  = document.getElementById('cartDrawer');
  const isOpen  = drawer.classList.contains('open');
  overlay.classList.toggle('open', !isOpen);
  drawer.classList.toggle('open', !isOpen);
  drawer.inert = isOpen;  // keeps the closed drawer out of the tab order
  document.querySelectorAll('.store-header, .store-main, .store-footer').forEach(el => { el.inert = !isOpen; });
  document.getElementById(isOpen ? 'cartToggle' : 'cartClose').focus();
  document.body.style.overflow = isOpen ? '' : 'hidden';
  // The toast would cover the drawer's Checkout button on phones
  if (!isOpen) document.getElementById('storeToast').style.display = 'none';
}

// ── Toast ─────────────────────────────────────────────────────────────────────
let toastTimer;
function showToast(msg) {
  const el = document.getElementById('storeToast');
  if (!el) return;
  el.innerHTML = `${escapeHtml(msg)}`;
  el.style.display = 'flex';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.style.display = 'none'; }, 2800);
}

// ── Init ──────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  updateCartUI();

  const toggle  = document.getElementById('cartToggle');
  const close   = document.getElementById('cartClose');
  const overlay = document.getElementById('cartOverlay');
  if (toggle)  toggle.addEventListener('click', toggleCart);
  if (close)   close.addEventListener('click', toggleCart);
  if (overlay) overlay.addEventListener('click', toggleCart);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && document.getElementById('cartDrawer').classList.contains('open')) toggleCart();
  });
});
