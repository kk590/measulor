/* Measulor Firebase Phone Auth — real SMS OTP in the browser */
(function (global) {
  let useFirebase = false;
  let firebaseAuth = null;
  let confirmationResult = null;

  function normalizePhone(raw) {
    let s = String(raw || "").replace(/[\s\-().]/g, "");
    if (/^[6-9]\d{9}$/.test(s)) s = "+91" + s;
    if (s && !s.startsWith("+")) s = "+" + s;
    return s;
  }

  async function init(api) {
    try {
      const { body } = await api("/api/auth/config");
      const cfg = (body && body.firebase) || {};
      if (!cfg.enabled || !cfg.apiKey || !cfg.projectId || !global.firebase) {
        useFirebase = false;
        return false;
      }
      global.firebase.initializeApp({
        apiKey: cfg.apiKey,
        authDomain: cfg.authDomain || cfg.projectId + ".firebaseapp.com",
        projectId: cfg.projectId,
        appId: cfg.appId || undefined,
        messagingSenderId: cfg.messagingSenderId || undefined,
      });
      firebaseAuth = global.firebase.auth();
      if (!document.getElementById("recaptcha-container")) {
        const d = document.createElement("div");
        d.id = "recaptcha-container";
        document.body.appendChild(d);
      }
      global.measulorRecaptcha = new global.firebase.auth.RecaptchaVerifier("recaptcha-container", {
        size: "invisible",
        callback: function () {},
      });
      useFirebase = true;
      return true;
    } catch (e) {
      console.warn("Firebase init failed", e);
      useFirebase = false;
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
    const cred = await confirmationResult.confirm(String(code).trim());
    const idToken = await cred.user.getIdToken();
    return api("/api/auth/firebase", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id_token: idToken, name: name || "" }),
    });
  }

  global.MeasulorFirebaseAuth = {
    init: init,
    enabled: function () { return useFirebase; },
    sendCode: sendCode,
    verifyCode: verifyCode,
    normalizePhone: normalizePhone,
  };
})(window);
