// Çevrimdışı Yâsîn: internet varken metin, meal ve ses telefona indirilir (IndexedDB), sonra internetsiz açılır.
"use strict";
(function () {
  var SURE = 36, API = "https://api.alquran.cloud/v1/surah/36/editions/quran-uthmani,tr.diyanet,ar.alafasy";
  var dbp = null, audio = null, cur = -1, sirali = false, curUrl = null, meta = null, sesli = {};
  function db() {
    if (!dbp) dbp = new Promise(function (res, rej) {
      var r = indexedDB.open("kuran_yasin", 1);
      r.onupgradeneeded = function () { r.result.createObjectStore("v"); };
      r.onsuccess = function () { res(r.result); }; r.onerror = function () { rej(r.error); };
    });
    return dbp;
  }
  function tx(mode, fn) {
    return db().then(function (d) { return new Promise(function (res, rej) {
      var t = d.transaction("v", mode), s = t.objectStore("v"), q = fn(s);
      t.oncomplete = function () { res(q && q.result); }; t.onerror = function () { rej(t.error); }; t.onabort = function () { rej(t.error); };
    }); });
  }
  function dget(k) { return tx("readonly", function (s) { return s.get(k); }); }
  function dput(k, v) { return tx("readwrite", function (s) { return s.put(v, k); }); }
  function dkeys() { return tx("readonly", function (s) { return s.getAllKeys(); }); }
  function dclear() { return tx("readwrite", function (s) { return s.clear(); }); }
  function $(id) { return document.getElementById(id); }
  function durdur() { sirali = false; if (audio) { audio.pause(); } cur = -1; isaret(); }
  function isaret() {
    var l = document.querySelectorAll(".yk"); for (var i = 0; i < l.length; i++) l[i].classList.toggle("yc", i === cur);
  }

  window.yasin = function () {
    bas.textContent = "Yâsîn";
    audio = audio || new Audio();
    durdur();
    el(geri() + '<div id="ys" class="mut">Yükleniyor…</div>');
    Promise.all([dget("meta"), dkeys()]).then(function (r) {
      meta = r[0] || null; sesli = {};
      (r[1] || []).forEach(function (k) { if (/^a\d+$/.test(k)) sesli[+k.slice(1)] = true; });
      meta ? okuyucu() : indirEkrani();
    }).catch(function () {
      $("ys").innerHTML = '<div class="msg bad">Bu tarayıcıda yerel depolama kullanılamıyor (gizli sekme olabilir). Normal sekmede aç.</div>';
    });
  };

  function indirEkrani(not) {
    $("ys").innerHTML = '<div class="box"><p>Yâsîn Sûresi (83 ayet): Arapça metin, okunuş, Diyanet meali ve Mişarî Râşid el-Afâsî sesi.</p>' +
      '<p>İnternetteyken <b>bir kez</b> indir. Sonra internetsiz de okuyup dinleyebilirsin. Ses dosyaları birkaç on MB tutabilir, Wi-Fi\'de indirmen önerilir.</p>' +
      (navigator.onLine ? "" : '<div class="msg bad">Şu an çevrimdışısın. İndirmek için internete bağlan.</div>') +
      (not ? '<div class="msg bad">' + esc(not) + "</div>" : "") +
      '<button class="btn" id="yi" onclick="yasinIndir()"' + (navigator.onLine ? "" : " disabled") + ">İndir</button><div id=\"yp\"></div></div>";
  }

  window.yasinIndir = function () {
    var btn = $("yi"), yp = $("yp"); btn.disabled = true;
    yp.innerHTML = '<div class="mut">Metin ve meal indiriliyor…</div>';
    try { if (navigator.storage && navigator.storage.persist) navigator.storage.persist(); } catch (e) {}
    fetch(API).then(function (r) { if (!r.ok) throw new Error("Sunucu yanıt vermedi (" + r.status + ")"); return r.json(); }).then(function (j) {
      var d = j.data; if (!d || d.length < 3) throw new Error("Beklenmeyen yanıt");
      var m = { ar: d[0].ayahs.map(function (a) { return a.text; }), tr: d[1].ayahs.map(function (a) { return a.text; }), url: d[2].ayahs.map(function (a) { return a.audio; }), tarih: Date.now() };
      return dput("meta", m).then(function () { meta = m; return sesIndir(); });
    }).then(function () { return dkeys(); }).then(function (k) {
      sesli = {}; k.forEach(function (x) { if (/^a\d+$/.test(x)) sesli[+x.slice(1)] = true; });
      okuyucu();
    }).catch(function (e) {
      if (meta) { okuyucu(); } else indirEkrani("İndirme başarısız: " + (e && e.message ? e.message : e) + ". İnternet bağlantını kontrol edip tekrar dene.");
    });
  };

  function sesIndir() {
    var kuyruk = [], toplam = meta.url.length, bitti = 0, hata = 0, yp = $("yp");
    meta.url.forEach(function (u, i) { if (u && !sesli[i]) kuyruk.push(i); else bitti++; });
    function guncelle() { if ($("yp")) $("yp").innerHTML = '<div class="bar"><div style="width:' + (100 * bitti / toplam) + '%"></div></div><div class="mut">Ses indiriliyor: ' + bitti + "/" + toplam + (hata ? " · " + hata + " hata" : "") + "</div>"; }
    guncelle();
    function is() {
      if (!kuyruk.length) return Promise.resolve();
      var i = kuyruk.shift();
      return fetch(meta.url[i]).then(function (r) { if (!r.ok) throw new Error("ses " + r.status); return r.blob(); })
        .then(function (b) { return dput("a" + i, b); }).then(function () { sesli[i] = true; bitti++; })
        .catch(function () { hata++; }).then(function () { guncelle(); return is(); });
    }
    return Promise.all([is(), is(), is()]).then(function () { if (hata) throw new Error(hata + " ayetin sesi indirilemedi; metin ve meal hazır, sesi sonra tekrar deneyebilirsin"); });
  }

  function okuyucu() {
    P.ys = P.ys || { o: true, m: true };
    var n = meta.ar.length, say = Object.keys(sesli).length, h = "";
    h += '<div class="box"><b>İndirildi</b> · ' + n + " ayet, " + say + " ses dosyası" + (say < n ? ' <span class="mut">(eksik ses var)</span>' : "") + '<div class="row" style="border:0">' +
      '<label class="chk"><input type="checkbox" id="yo" ' + (P.ys.o ? "checked" : "") + ' onchange="yasinAyar()"> Okunuş</label>' +
      '<label class="chk"><input type="checkbox" id="ym" ' + (P.ys.m ? "checked" : "") + ' onchange="yasinAyar()"> Meal</label></div>' +
      '<button class="btn" onclick="yasinCal(0,true)">▶ Baştan sırayla çal</button> <button class="btn alt" onclick="yasinDur()">⏹ Durdur</button>' +
      (say < n ? ' <button class="btn alt" id="yi" onclick="yasinIndir()">Eksik sesleri indir</button><div id="yp"></div>' : '<div id="yp"></div>') + "</div>";
    h += '<div class="box c">' + ar("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", 1.8, "c") + '<div class="mut yo">' + esc(okunus("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", 1, 1)) + "</div></div>";
    for (var i = 0; i < n; i++) {
      var t = meta.ar[i];
      if (i === 0) { var p = t.split(/\s+/).filter(Boolean); if (p.length > 4) t = p.slice(4).join(" "); }
      h += '<div class="box yk" id="y' + i + '"><div class="mut"><b>' + (i + 1) + '. ayet</b> ' + (sesli[i] ? '<button class="btn alt" style="padding:3px 10px" onclick="yasinCal(' + i + ',false)">▶ Dinle</button>' : "· ses yok") + "</div>" +
        ar(t, 1.9) + '<div class="yo">' + esc(okunus(meta.ar[i], SURE, i + 1)) + '</div><div class="mut ym">' + esc(meta.tr[i] || "") + "</div></div>";
    }
    h += '<p><button class="btn alt" onclick="yasinSil()">İndirilenleri sil</button></p>';
    $("ys").innerHTML = h; yasinAyar();
  }
  window.yasinAyar = function () {
    var o = $("yo"), m = $("ym"); if (!o || !m) return; P.ys.o = o.checked; P.ys.m = m.checked; kaydet();
    var a = document.querySelectorAll(".yo"), b = document.querySelectorAll(".ym");
    for (var i = 0; i < a.length; i++) a[i].style.display = o.checked ? "" : "none";
    for (i = 0; i < b.length; i++) b[i].style.display = m.checked ? "" : "none";
  };
  window.yasinDur = durdur;
  window.yasinCal = function (i, seri) {
    sirali = !!seri;
    if (!sesli[i]) { if (sirali && i + 1 < meta.ar.length) return window.yasinCal(i + 1, true); return; }
    dget("a" + i).then(function (b) {
      if (!b) return;
      if (curUrl) URL.revokeObjectURL(curUrl);
      curUrl = URL.createObjectURL(b); audio.src = curUrl; cur = i; isaret();
      var e = $("y" + i); if (e && e.scrollIntoView) e.scrollIntoView({ block: "center", behavior: "smooth" });
      audio.onended = function () { if (sirali && cur + 1 < meta.ar.length) window.yasinCal(cur + 1, true); else { cur = -1; isaret(); } };
      return audio.play();
    }).catch(function () {});
  };
  window.yasinSil = function () {
    if (!window.confirm("İndirilen Yâsîn verisi silinsin mi?")) return;
    durdur(); dclear().then(function () { meta = null; sesli = {}; window.yasin(); });
  };
})();
