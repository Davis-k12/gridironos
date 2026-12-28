/* GridironOS dynasty data: storage.
   League data stays on this device. It is never sent to GridironOS, GitHub or the cloud feed. */
(function () {
  "use strict";
  var DB = "gridironos_dynasty", VERSION = 1;
  var opening = null;
  var memory = null; // used when the browser blocks storage (private windows)

  function open() {
    if (memory) return Promise.resolve(null);
    if (opening) return opening;
    opening = new Promise(function (ok) {
      function fallback() { memory = memory || {}; ok(null); }
      try {
        var req = indexedDB.open(DB, VERSION);
        req.onupgradeneeded = function () {
          if (!req.result.objectStoreNames.contains("leagues")) req.result.createObjectStore("leagues", { keyPath: "uid" });
        };
        req.onsuccess = function () {
          var db = req.result;
          db.onversionchange = function () { db.close(); opening = null; };
          ok(db);
        };
        req.onerror = fallback;
        req.onblocked = fallback;
      } catch (e) { fallback(); }
    });
    return opening;
  }

  function run(mode, work) {
    return open().then(function (db) {
      if (!db) return work(null);
      return new Promise(function (ok, fail) {
        var tx = db.transaction("leagues", mode);
        var req = work(tx.objectStore("leagues"));
        tx.oncomplete = function () { ok(req ? req.result : undefined); };
        tx.onerror = tx.onabort = function () { fail(tx.error || new Error("Could not save on this device")); };
      });
    });
  }

  var copy = function (x) { return x === undefined || x === null ? null : JSON.parse(JSON.stringify(x)); };

  window.DynastyStore = {
    get: function (uid) {
      return run("readonly", function (s) { return s ? s.get(uid) : (memory[uid] || null); }).then(copy);
    },
    put: function (league) {
      return run("readwrite", function (s) { if (s) return s.put(copy(league)); memory[league.uid] = copy(league); });
    },
    remove: function (uid) {
      return run("readwrite", function (s) { if (s) return s.delete(uid); delete memory[uid]; });
    },
    clear: function () {
      return run("readwrite", function (s) { if (s) return s.clear(); memory = {}; });
    },
    isTemporary: function () { return !!memory; }
  };
})();
