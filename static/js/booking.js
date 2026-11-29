// Booking form: add/remove passenger blocks to match traveler count,
// keep the price summary live, and give quick client-side validation.
(function () {
  const form = document.getElementById("booking-form");
  if (!form) return;

  const select = document.getElementById("travelers");
  const container = document.getElementById("passengers");
  const price = parseFloat(form.dataset.price);
  const sumN = document.getElementById("sum-n");
  const sumTotal = document.getElementById("sum-total");

  const fmt = (n) => "PKR " + Math.round(n).toLocaleString("en-US");

  function blockHTML(i) {
    return `
      <fieldset class="passenger">
        <legend>Passenger <span class="pnum">${i}</span></legend>
        <div class="four">
          <label>Full name <input name="p_name" required></label>
          <label>Age <input name="p_age" type="number" min="0" max="120" required></label>
          <label>Gender
            <select name="p_gender" required>
              <option value="">Select</option><option>Male</option><option>Female</option><option>Other</option>
            </select>
          </label>
          <label>CNIC / Passport no. <input name="p_id" required></label>
        </div>
      </fieldset>`;
  }

  function sync() {
    const n = parseInt(select.value, 10) || 1;
    let blocks = container.querySelectorAll(".passenger");
    while (blocks.length < n) {
      container.insertAdjacentHTML("beforeend", blockHTML(blocks.length + 1));
      blocks = container.querySelectorAll(".passenger");
    }
    while (blocks.length > n) {
      blocks[blocks.length - 1].remove();
      blocks = container.querySelectorAll(".passenger");
    }
    sumN.textContent = n;
    sumTotal.textContent = fmt(price * n);
  }

  select.addEventListener("change", sync);

  // Family bookings: show (and require) the family name only when "Family" is chosen.
  const typeSel = document.getElementById("booking-type");
  const famWrap = document.getElementById("family-name-wrap");
  const famInput = document.getElementById("family-name");
  function syncType() {
    if (!typeSel || !famWrap || !famInput) return;
    const family = typeSel.value === "Family";
    famWrap.style.display = family ? "" : "none"; // label{display:grid} would override [hidden]
    famInput.required = family;
  }
  if (typeSel) typeSel.addEventListener("change", syncType);
  syncType();

  // Preselect traveler count from ?travelers= on first load (GET flow).
  const wanted = new URLSearchParams(location.search).get("travelers");
  if (wanted && !container.dataset.rendered && !form.querySelector(".flash-error")) {
    const opt = [...select.options].find((o) => o.value === wanted);
    if (opt) select.value = wanted;
  }
  sync();

  form.addEventListener("submit", function (e) {
    let firstBad = null;
    form.querySelectorAll("input[required], select[required]").forEach((el) => {
      const bad = !el.value.trim();
      el.classList.toggle("invalid", bad);
      if (bad && !firstBad) firstBad = el;
    });
    if (firstBad) {
      e.preventDefault();
      firstBad.focus();
    }
  });
})();
