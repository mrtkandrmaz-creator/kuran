// Çevrimdışı sûreler: internet varken metin, meal ve ses telefona indirilir (IndexedDB), sonra internetsiz açılır.
// Yeni sûre eklemek için SURELER listesine bir satır eklemek yeterlidir.
"use strict";
(function () {
  var SURELER = [{ no: 36, ad: "Yâsîn", ayet: 83 }, { no: 48, ad: "Fetih", ayet: 29 }];
  var dbp = null, audio = null, cur = -1, sirali = false, curUrl = null, S = null, meta = null, sesli = {};
  // Yâsîn eski sürümde önek olmadan kaydedildi; telefondaki kayıt kaybolmasın diye aynı biçimi koruyoruz.
  function pre(no) { return no === 36 ? "" : no + ":"; }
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
  function ddel(k) { return tx("readwrite", function (s) { return s.delete(k); }); }
  function sesAnahtarlari(no, keys) {
    var p = pre(no), out = {};
    keys.forEach(function (k) {
      if (typeof k !== "string") return;
      if (no === 36) { if (/^a\d+$/.test(k)) out[+k.slice(1)] = true; }
      else if (k.indexOf(p + "a") === 0 && /^\d+:a\d+$/.test(k)) out[+k.slice(p.length + 1)] = true;
    });
    return out;
  }
  function $(id) { return document.getElementById(id); }
  function durdur() { sirali = false; if (audio) audio.pause(); cur = -1; isaret(); }
  function isaret() { var l = document.querySelectorAll(".yk"); for (var i = 0; i < l.length; i++) l[i].classList.toggle("yc", i === cur); }
  function bul(no) { return SURELER.filter(function (s) { return s.no === no; })[0]; }

  /* ---------- İndirilenler kartı ---------- */
  window.indirilenler = function () {
    bas.textContent = "İndirilenler";
    audio = audio || new Audio(); durdur();
    el(geri() + '<p class="mut">İnternetteyken bir kez indir, sonra internetsiz oku ve dinle. Veriler yalnızca bu telefonda saklanır.</p><div id="ih" class="mut">Yükleniyor…</div>');
    dkeys().then(function (keys) {
      var h = '<div class="grid">';
      SURELER.forEach(function (s) {
        var ok = keys.indexOf(pre(s.no) + "meta") >= 0, n = Object.keys(sesAnahtarlari(s.no, keys)).length;
        h += '<button class="kart" onclick="sureAc(' + s.no + ')"><i>' + (ok ? "✅" : "⬇️") + "</i><b>" + s.ad + " Sûresi</b><span>" + s.ayet + " ayet · " + (ok ? "indirildi" + (n < s.ayet ? " (eksik ses)" : "") : "indirilmedi") + "</span></button>";
      });
      $("ih").outerHTML = h + "</div>";
    }).catch(function () { $("ih").innerHTML = '<div class="msg bad">Bu tarayıcıda yerel depolama kullanılamıyor (gizli sekme olabilir). Normal sekmede aç.</div>'; });
  };

  window.sureAc = function (no) {
    S = bul(no); bas.textContent = S.ad;
    audio = audio || new Audio(); durdur();
    el(geri("indirilenler()") + '<div id="ys" class="mut">Yükleniyor…</div>');
    Promise.all([dget(pre(no) + "meta"), dkeys()]).then(function (r) {
      meta = r[0] || null; sesli = sesAnahtarlari(no, r[1] || []);
      meta ? okuyucu() : indirEkrani();
    }).catch(function () { $("ys").innerHTML = '<div class="msg bad">Yerel depolama kullanılamıyor.</div>'; });
  };

  function indirEkrani(not) {
    $("ys").innerHTML = '<div class="box"><p>' + S.ad + " Sûresi (" + S.ayet + " ayet): Arapça metin, okunuş, Diyanet meali ve Mişarî Râşid el-Afâsî sesi.</p>" +
      '<p>İnternetteyken <b>bir kez</b> indir. Ses dosyaları birkaç on MB tutabilir, Wi-Fi\'de indirmen önerilir.</p>' +
      (navigator.onLine ? "" : '<div class="msg bad">Şu an çevrimdışısın. İndirmek için internete bağlan.</div>') +
      (not ? '<div class="msg bad">' + esc(not) + "</div>" : "") +
      '<button class="btn" id="yi" onclick="sureIndir()"' + (navigator.onLine ? "" : " disabled") + '>İndir</button><div id="yp"></div></div>';
  }

  window.sureIndir = function () {
    var no = S.no, btn = $("yi"); btn.disabled = true;
    $("yp").innerHTML = '<div class="mut">Metin ve meal indiriliyor…</div>';
    try { if (navigator.storage && navigator.storage.persist) navigator.storage.persist(); } catch (e) {}
    var api = "https://api.alquran.cloud/v1/surah/" + no + "/editions/quran-uthmani,tr.diyanet,ar.alafasy";
    fetch(api).then(function (r) { if (!r.ok) throw new Error("Sunucu yanıt vermedi (" + r.status + ")"); return r.json(); }).then(function (j) {
      var d = j.data; if (!d || d.length < 3) throw new Error("Beklenmeyen yanıt");
      var m = { ar: d[0].ayahs.map(function (a) { return a.text; }), tr: d[1].ayahs.map(function (a) { return a.text; }), url: d[2].ayahs.map(function (a) { return a.audio; }), tarih: Date.now() };
      return dput(pre(no) + "meta", m).then(function () { meta = m; return sesIndir(); });
    }).then(function () { return dkeys(); }).then(function (k) { sesli = sesAnahtarlari(no, k); okuyucu(); })
      .catch(function (e) { if (meta) okuyucu(); else indirEkrani("İndirme başarısız: " + (e && e.message ? e.message : e) + ". İnternet bağlantını kontrol edip tekrar dene."); });
  };

  function sesIndir() {
    var no = S.no, kuyruk = [], toplam = meta.url.length, bitti = 0, hata = 0;
    meta.url.forEach(function (u, i) { if (u && !sesli[i]) kuyruk.push(i); else bitti++; });
    function guncelle() { if ($("yp")) $("yp").innerHTML = '<div class="bar"><div style="width:' + (100 * bitti / toplam) + '%"></div></div><div class="mut">Ses indiriliyor: ' + bitti + "/" + toplam + (hata ? " · " + hata + " hata" : "") + "</div>"; }
    guncelle();
    function is() {
      if (!kuyruk.length) return Promise.resolve();
      var i = kuyruk.shift();
      return fetch(meta.url[i]).then(function (r) { if (!r.ok) throw new Error("ses " + r.status); return r.blob(); })
        .then(function (b) { return dput(pre(no) + "a" + i, b); }).then(function () { sesli[i] = true; bitti++; })
        .catch(function () { hata++; }).then(function () { guncelle(); return is(); });
    }
    return Promise.all([is(), is(), is()]).then(function () { if (hata) throw new Error(hata + " ayetin sesi indirilemedi; metin ve meal hazır, sesi sonra tekrar deneyebilirsin"); });
  }

  function okuyucu() {
    P.ys = P.ys || { o: true, m: true };
    var no = S.no, n = meta.ar.length, say = Object.keys(sesli).length, h = "";
    h += '<div class="box"><b>İndirildi</b> · ' + n + " ayet, " + say + " ses dosyası" + (say < n ? ' <span class="mut">(eksik ses var)</span>' : "") + '<div class="row" style="border:0">' +
      '<label class="chk"><input type="checkbox" id="yo" ' + (P.ys.o ? "checked" : "") + ' onchange="sureAyar()"> Okunuş</label>' +
      '<label class="chk"><input type="checkbox" id="ym" ' + (P.ys.m ? "checked" : "") + ' onchange="sureAyar()"> Meal</label></div>' +
      '<button class="btn" onclick="sureCal(0,true)">▶ Baştan sırayla çal</button> <button class="btn alt" onclick="sureDur()">⏹ Durdur</button>' +
      (say < n ? ' <button class="btn alt" id="yi" onclick="sureIndir()">Eksik sesleri indir</button>' : "") + '<div id="yp"></div></div>';
    h += '<div class="box c">' + ar("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", 1.8, "c") + '<div class="mut yo">' + esc(okunus("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", 1, 1)) + "</div></div>";
    for (var i = 0; i < n; i++) {
      var t = meta.ar[i];
      if (i === 0) { var p = t.split(/\s+/).filter(Boolean); if (p.length > 4 && p[0] === "بِسْمِ") t = p.slice(4).join(" "); }
      h += '<div class="box yk" id="y' + i + '"><div class="mut"><b>' + (i + 1) + '. ayet</b> ' + (sesli[i] ? '<button class="btn alt" style="padding:3px 10px" onclick="sureCal(' + i + ',false)">▶ Dinle</button>' : "· ses yok") + "</div>" +
        ar(t, 1.9) + '<div class="yo">' + esc(okunus(meta.ar[i], no, i + 1)) + '</div><div class="mut ym">' + esc(meta.tr[i] || "") + "</div></div>";
    }
    h += '<p><button class="btn alt" onclick="sureSil()">Bu sûreyi sil</button></p>';
    $("ys").innerHTML = h; sureAyar();
  }
  window.sureAyar = function () {
    var o = $("yo"), m = $("ym"); if (!o || !m) return; P.ys.o = o.checked; P.ys.m = m.checked; kaydet();
    var a = document.querySelectorAll(".yo"), b = document.querySelectorAll(".ym");
    for (var i = 0; i < a.length; i++) a[i].style.display = o.checked ? "" : "none";
    for (i = 0; i < b.length; i++) b[i].style.display = m.checked ? "" : "none";
  };
  window.sureDur = durdur;
  window.sureCal = function (i, seri) {
    sirali = !!seri;
    if (!sesli[i]) { if (sirali && i + 1 < meta.ar.length) return window.sureCal(i + 1, true); return; }
    dget(pre(S.no) + "a" + i).then(function (b) {
      if (!b) return;
      if (curUrl) URL.revokeObjectURL(curUrl);
      curUrl = URL.createObjectURL(b); audio.src = curUrl; cur = i; isaret();
      var e = $("y" + i); if (e && e.scrollIntoView) e.scrollIntoView({ block: "center", behavior: "smooth" });
      audio.onended = function () { if (sirali && cur + 1 < meta.ar.length) window.sureCal(cur + 1, true); else { cur = -1; isaret(); } };
      return audio.play();
    }).catch(function () {});
  };
  window.sureSil = function () {
    if (!window.confirm(S.ad + " Sûresi silinsin mi?")) return;
    durdur();
    var no = S.no;
    dkeys().then(function (keys) {
      var p = pre(no), sil = keys.filter(function (k) { return typeof k === "string" && (no === 36 ? (k === "meta" || /^a\d+$/.test(k)) : k.indexOf(p) === 0); });
      return Promise.all(sil.map(ddel));
    }).then(function () { meta = null; sesli = {}; window.indirilenler(); });
  };
})();
