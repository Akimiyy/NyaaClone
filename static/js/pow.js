(() => {
  const K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
  ];
  const rotr = (x, n) => (x >>> n) | (x << (32 - n));

  function firstWord(text) {
    const length = text.length;
    const size = (((length + 8) >> 6) + 1) * 16;
    const message = new Uint32Array(size);
    for (let i = 0; i < length; i++) {
      message[i >> 2] |= text.charCodeAt(i) << (24 - (i % 4) * 8);
    }
    message[length >> 2] |= 0x80 << (24 - (length % 4) * 8);
    message[size - 1] = length * 8;

    const hash = Uint32Array.of(0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
      0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19);
    const w = new Uint32Array(64);

    for (let offset = 0; offset < size; offset += 16) {
      let [a, b, c, d, e, f, g, h] = hash;
      for (let t = 0; t < 64; t++) {
        if (t < 16) {
          w[t] = message[offset + t];
        } else {
          const s0 = rotr(w[t - 15], 7) ^ rotr(w[t - 15], 18) ^ (w[t - 15] >>> 3);
          const s1 = rotr(w[t - 2], 17) ^ rotr(w[t - 2], 19) ^ (w[t - 2] >>> 10);
          w[t] = w[t - 16] + s0 + w[t - 7] + s1;
        }
        const t1 = (h + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25))
          + ((e & f) ^ (~e & g)) + K[t] + w[t]) | 0;
        const t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22))
          + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        h = g;
        g = f;
        f = e;
        e = (d + t1) | 0;
        d = c;
        c = b;
        b = a;
        a = (t1 + t2) | 0;
      }
      [a, b, c, d, e, f, g, h].forEach((value, i) => { hash[i] += value; });
    }
    return hash[0];
  }

  async function solve(challenge, bits) {
    for (let nonce = 0; ; nonce++) {
      if (firstWord(`${challenge}:${nonce}`) >>> (32 - bits) === 0) return nonce;
      if (nonce % 2000 === 1999) await new Promise((resolve) => setTimeout(resolve));
    }
  }

  function setField(form, name, value) {
    let input = form.querySelector(`input[name="${name}"]`);
    if (!input) {
      input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      form.append(input);
    }
    input.value = value;
  }

  function protect(form, purpose) {
    let busy = false;
    const button = form.querySelector('[type="submit"], button:not([type])');

    form.addEventListener("submit", async (event) => {
      if (event.defaultPrevented) return;
      event.preventDefault();
      if (busy) return;
      busy = true;

      const label = button?.innerHTML;
      if (button) {
        button.disabled = true;
        button.textContent = "Checking...";
      }

      try {
        const response = await fetch(`/pow/${purpose}`, { cache: "no-store" });
        if (!response.ok) throw new Error(response.statusText);
        const data = await response.json();
        if (data.required) {
          setField(form, "pow_challenge", data.challenge);
          setField(form, "pow_nonce", await solve(data.challenge, data.bits));
        }
        HTMLFormElement.prototype.submit.call(form);
      } catch {
        alert("The anti-spam check could not run. Reload the page and try again.");
      } finally {
        busy = false;
        if (button) {
          button.disabled = false;
          button.innerHTML = label;
        }
      }
    });
  }

  const upload = document.querySelector('input[type="file"][name="torrent"]')?.form;
  const register = document.querySelector('input[name="mode"][value="register"]')?.form;
  if (upload) protect(upload, "upload");
  if (register) protect(register, "register");
})();