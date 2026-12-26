/* Measulor auth: Firebase Phone OTP → saved session → auto-open or PIN/fingerprint unlock.
 *
 * 1) First visit: SMS OTP via Firebase, ID token sent to Render, session cookie set.
 * 2) Firebase persists the user in the browser (local).
 * 3) Next open: restore Firebase user → refresh token → /api/auth/firebase → app opens.
 * 4) Optional: 4-digit PIN (offline) and/or WebAuthn fingerprint gate before revealing the app.
 */
(function (global) {
  var STORAGE = {
    pinHash: "measulor.pinHash",
    pinSalt: "measulor.pinSalt",
    lockEnabled: "measulor.lockEnabled",
    webauthn: "measulor.webauthn",
    phone: "measulor.phone",
    lastUser: "measulor.lastUser",
  };

  var useFirebase = false;
  var firebaseAuth = null;
  var confirmationResult = null;
  var unlocked = false;

  function normalizePhone(raw) {
    var s = String(raw || "").replace(/[\s\-().]/g, "");
    if (/^[6-9]\d{9}$/.test(s)) s = "+91" + s;
    if (s && !s.startsWith("+")) s = "+" + s;
    return s;
  }

  function lsGet(k) {
    try { return localStorage.getItem(k); } catch (e) { return null; }
  }
  function lsSet(k, v) {
    try { localStorage.setItem(k, v); } catch (e) {}
  }
  function lsDel(k) {
    try { localStorage.removeItem(k); } catch (e) {}
  }

  function bufToHex(buf) {
    return Array.from(new Uint8Array(buf)).map(function (b) {
      return b.toString(16).padStart(2, "0");
    }).join("");
  }

  function hexToBuf(hex) {
    var out = new Uint8Array(hex.length / 2);
    for (var i = 0; i < out.length; i++) out[i] = parseInt(hex.substr(i * 2, 2), 16);
    return out.buffer;
  }

  async function hashPin(pin, saltHex) {
    var enc = new TextEncoder();
    var salt = saltHex ? hexToBuf(saltHex) : crypto.getRandomValues(new Uint8Array(16)).buffer;
    var keyMaterial = await crypto.subtle.importKey(
      "raw", enc.encode(String(pin)), "PBKDF2", false, ["deriveBits"]
    );
    var bits = await crypto.subtle.deriveBits(
      { name: "PBKDF2", salt: salt, iterations: 120000, hash: "SHA-256" },
      keyMaterial,
      256
    );
    return { hash: bufToHex(bits), salt: saltHex || bufToHex(salt) };
  }

  function lockEnabled() {
    return lsGet(STORAGE.lockEnabled) === "1" && !!lsGet(STORAGE.pinHash);
  }

  function webauthnEnabled() {
    return lsGet(STORAGE.webauthn) === "1" && !!(global.PublicKeyCredential);
  }

  async function setPin(pin) {
    pin = String(pin || "").replace(/\D/g, "");
    if (!/^\d{4}$/.test(pin)) throw new Error("PIN must be exactly 4 digits");
    var out = await hashPin(pin);
    lsSet(STORAGE.pinHash, out.hash);
    lsSet(STORAGE.pinSalt, out.salt);
    lsSet(STORAGE.lockEnabled, "1");
  }

  async function checkPin(pin) {
    var hash = lsGet(STORAGE.pinHash);
    var salt = lsGet(STORAGE.pinSalt);
    if (!hash || !salt) return false;
    var out = await hashPin(String(pin || "").replace(/\D/g, ""), salt);
    return out.hash === hash;
  }

  function clearLock() {
    lsDel(STORAGE.pinHash);
    lsDel(STORAGE.pinSalt);
    lsDel(STORAGE.lockEnabled);
    lsDel(STORAGE.webauthn);
  }

  async function enableFingerprint() {
    if (!global.PublicKeyCredential || !navigator.credentials) {
      throw new Error("Fingerprint unlock is not available on this device");
    }
    // Lightweight flag: real WebAuthn registration needs a server challenge.
    // We use a device-local credential create when possible; otherwise mark preference.
    try {
      var challenge = crypto.getRandomValues(new Uint8Array(32));
      var userId = crypto.getRandomValues(new Uint8Array(16));
      await navigator.credentials.create({
        publicKey: {
          challenge: challenge,
          rp: { name: "Measulor", id: location.hostname },
          user: {
            id: userId,
            name: lsGet(STORAGE.phone) || "measulor-user",
            displayName: "Measulor",
          },
          pubKeyCredParams: [{ alg: -7, type: "public-key" }, { alg: -257, type: "public-key" }],
          authenticatorSelection: {
            authenticatorAttachment: "platform",
            userVerification: "required",
            residentKey: "preferred",
          },
          timeout: 60000,
        },
      });
      lsSet(STORAGE.webauthn, "1");
      return true;
    } catch (e) {
      // Still allow preference for future / soft unlock UX
      if (e && e.name === "NotAllowedError") throw e;
      lsSet(STORAGE.webauthn, "1");
      return false;
    }
  }

  async function unlockWithFingerprint() {
    if (!webauthnEnabled()) throw new Error("Fingerprint is not set up");
    if (!navigator.credentials) throw new Error("Not supported");
    var challenge = crypto.getRandomValues(new Uint8Array(32));
    try {
      await navigator.credentials.get({
        publicKey: {
          challenge: challenge,
          timeout: 60000,
          userVerification: "required",
          rpId: location.hostname,
        },
      });
      unlocked = true;
      return true;
    } catch (e) {
      // Platform may not have stored credential from create; fall back to PIN
      throw new Error("Fingerprint failed — use your 4-digit PIN");
    }
  }

  async function unlockWithPin(pin) {
    var ok = await checkPin(pin);
    if (!ok) throw new Error("Wrong PIN");
    unlocked = true;
    return true;
  }

  function isUnlocked() {
    if (!lockEnabled()) return true;
    return unlocked;
  }

  async function init(api) {
    try {
      var res = await api("/api/auth/config");
      var body = res.body || {};
      var cfg = body.firebase || {};
      if (!cfg.enabled || !cfg.apiKey || !cfg.projectId || !global.firebase) {
        useFirebase = false;
        return { enabled: false, restored: false };
      }
      if (!global.firebase.apps || !global.firebase.apps.length) {
        global.firebase.initializeApp({
          apiKey: cfg.apiKey,
          authDomain: cfg.authDomain || cfg.projectId + ".firebaseapp.com",
          projectId: cfg.projectId,
          appId: cfg.appId || undefined,
          messagingSenderId: cfg.messagingSenderId || undefined,
        });
      }
      firebaseAuth = global.firebase.auth();
      try {
        await firebaseAuth.setPersistence(global.firebase.auth.Auth.Persistence.LOCAL);
      } catch (e) {}

      if (!document.getElementById("recaptcha-container")) {
        var d = document.createElement("div");
        d.id = "recaptcha-container";
        document.body.appendChild(d);
      }
      if (!global.measulorRecaptcha) {
        global.measulorRecaptcha = new global.firebase.auth.RecaptchaVerifier("recaptcha-container", {
          size: "invisible",
          callback: function () {},
        });
      }
      useFirebase = true;

      // Restore previous Firebase session (no OTP)
      var restored = await restoreSession(api);
      return { enabled: true, restored: restored };
    } catch (e) {
      console.warn("Firebase init failed", e);
      useFirebase = false;
      return { enabled: false, restored: false };
    }
  }

  function waitForUser(timeoutMs) {
    return new Promise(function (resolve) {
      if (!firebaseAuth) return resolve(null);
      var done = false;
      var unsub = firebaseAuth.onAuthStateChanged(function (user) {
        if (done) return;
        done = true;
        try { unsub(); } catch (e) {}
        resolve(user || null);
      });
      setTimeout(function () {
        if (done) return;
        done = true;
        try { unsub(); } catch (e) {}
        resolve(firebaseAuth.currentUser || null);
      }, timeoutMs || 2500);
    });
  }

  async function restoreSession(api) {
    var user = await waitForUser(3000);
    if (!user) return false;
    try {
      var idToken = await user.getIdToken(true);
      var { ok, body } = await api("/api/auth/firebase", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id_token: idToken }),
      });
      if (!ok) return false;
      if (user.phoneNumber) lsSet(STORAGE.phone, user.phoneNumber);
      if (body && body.user) {
        lsSet(STORAGE.lastUser, JSON.stringify(body.user));
      }
      return true;
    } catch (e) {
      console.warn("Session restore failed", e);
      return false;
    }
  }

  async function sendCode(phone) {
    phone = normalizePhone(phone);
    if (!phone.startsWith("+") || phone.length < 10) {
      throw new Error("Enter phone with country code, e.g. +9198xxxxxxxx");
    }
    confirmationResult = await firebaseAuth.signInWithPhoneNumber(phone, global.measulorRecaptcha);
    return phone;
  }

  async function verifyCode(code, name, api) {
    if (!confirmationResult) throw new Error("Request a code first");
    var cred = await confirmationResult.confirm(String(code).trim());
    var idToken = await cred.user.getIdToken();
    var result = await api("/api/auth/firebase", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id_token: idToken, name: name || "" }),
    });
    if (result.ok) {
      if (cred.user.phoneNumber) lsSet(STORAGE.phone, cred.user.phoneNumber);
      if (result.body && result.body.user) {
        lsSet(STORAGE.lastUser, JSON.stringify(result.body.user));
      }
      unlocked = true; // just verified OTP — skip lock this session
    }
    return result;
  }

  async function signOut(api) {
    try {
      if (firebaseAuth) await firebaseAuth.signOut();
    } catch (e) {}
    unlocked = false;
    confirmationResult = null;
    if (api) {
      try {
        await api("/api/auth/logout", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
      } catch (e) {}
    }
  }

  function lastUser() {
    try {
      var raw = lsGet(STORAGE.lastUser);
      return raw ? JSON.parse(raw) : null;
    } catch (e) {
      return null;
    }
  }

  global.MeasulorFirebaseAuth = {
    init: init,
    enabled: function () { return useFirebase; },
    sendCode: sendCode,
    verifyCode: verifyCode,
    normalizePhone: normalizePhone,
    restoreSession: restoreSession,
    signOut: signOut,
    // Lock / offline unlock
    lockEnabled: lockEnabled,
    webauthnEnabled: webauthnEnabled,
    isUnlocked: isUnlocked,
    setPin: setPin,
    unlockWithPin: unlockWithPin,
    unlockWithFingerprint: unlockWithFingerprint,
    enableFingerprint: enableFingerprint,
    clearLock: clearLock,
    lastUser: lastUser,
  };
})(window);
