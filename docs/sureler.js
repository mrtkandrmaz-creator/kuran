// Çevrimdışı sûreler: internet varken metin, meal ve ses telefona indirilir (IndexedDB), sonra internetsiz açılır.
// Yeni sûre eklemek için SURELER listesine bir satır eklemek yeterlidir.
"use strict";
(function () {
  var NAMAZ = "Namaz sûreleri", DIGER = "Diğer sûreler";
  var SURELER = [
    { no: 1, ad: "Fâtiha", ayet: 7, g: NAMAZ }, { no: 105, ad: "Fîl", ayet: 5, g: NAMAZ }, { no: 106, ad: "Kureyş", ayet: 4, g: NAMAZ },
    { no: 107, ad: "Mâûn", ayet: 7, g: NAMAZ }, { no: 108, ad: "Kevser", ayet: 3, g: NAMAZ }, { no: 109, ad: "Kâfirûn", ayet: 6, g: NAMAZ },
    { no: 110, ad: "Nasr", ayet: 3, g: NAMAZ }, { no: 111, ad: "Tebbet", ayet: 5, g: NAMAZ }, { no: 112, ad: "İhlâs", ayet: 4, g: NAMAZ },
    { no: 113, ad: "Felak", ayet: 5, g: NAMAZ }, { no: 114, ad: "Nâs", ayet: 6, g: NAMAZ },
    { no: 36, ad: "Yâsîn", ayet: 83, g: DIGER }, { no: 48, ad: "Fetih", ayet: 29, g: DIGER },
    { no: 67, ad: "Mülk (Tebâreke)", ayet: 30, g: DIGER }, { no: 78, ad: "Nebe", ayet: 40, g: DIGER }, { no: 56, ad: "Vâkıa", ayet: 96, g: DIGER }, { no: 62, ad: "Cuma", ayet: 11, g: DIGER }
  ];
  window.SURE_AD = {}; SURELER.forEach(function (s) { window.SURE_AD[s.no] = s.ad; });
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
  function durdur() { sirali = false; if (audio) audio.pause(); cur = -1; if (typeof onbellekTemizle === "function") onbellekTemizle(); isaret(); }
  function isaret() {
    var l = document.querySelectorAll(".yk"); for (var i = 0; i < l.length; i++) l[i].classList.toggle("yc", i === cur);
    var mp = $("mp"); if (!mp) return;
    if (cur >= 0 && S) { mp.hidden = false; $("mpt").textContent = S.ad + " · " + (cur + 1) + ". ayet"; $("mpp").textContent = audio && audio.paused ? "▶" : "⏸"; } else mp.hidden = true;
  }
  function bul(no) { return SURELER.filter(function (s) { return s.no === no; })[0]; }

  /* ---------- İndirilenler kartı ---------- */
  var tumKeys = [];
  function durumu(s) { var ok = tumKeys.indexOf(pre(s.no) + "meta") >= 0, n = Object.keys(sesAnahtarlari(s.no, tumKeys)).length; return { ok: ok, n: n }; }
  window.indirilenler = function () {
    bas.textContent = "İndirilenler";
    audio = audio || new Audio(); durdur();
    el(geri() + '<p class="mut">İnternetteyken bir kez indir, sonra internetsiz oku ve dinle. Veriler yalnızca bu telefonda saklanır.</p><div id="ih" class="mut">Yükleniyor…</div>');
    dkeys().then(function (keys) {
      tumKeys = keys; var h = "";
      [NAMAZ, DIGER].forEach(function (g) {
        var l = SURELER.filter(function (s) { return s.g === g; }), inen = l.filter(function (s) { return durumu(s).ok; }).length;
        h += "<h3>" + g + ' <span class="mut">(' + inen + "/" + l.length + ")</span></h3>";
        if (g === NAMAZ) h += '<p class="mut">Fâtiha\'dan Nâs\'a mushaf sırasıyla. Namazda okunan sûreler.</p><button class="btn" id="gb" onclick="grupIndir()"' + (inen === l.length ? " disabled" : "") + ">" + (inen === l.length ? "Hepsi indirildi" : "Hepsini sırayla indir") + '</button><div id="gp"></div>';
        h += '<div class="grid" style="margin-top:10px">';
        l.forEach(function (s) {
          var d = durumu(s);
          h += '<button class="kart" onclick="sureAc(' + s.no + ')"><i>' + (d.ok ? "✅" : "⬇️") + "</i><b>" + s.ad + "</b><span>" + s.ayet + " ayet · " + (d.ok ? "indirildi" + (d.n < s.ayet ? " (eksik ses)" : "") : "indirilmedi") + "</span></button>";
        });
        h += "</div>";
      });
      $("ih").outerHTML = h;
    }).catch(function () { $("ih").innerHTML = '<div class="msg bad">Bu tarayıcıda yerel depolama kullanılamıyor (gizli sekme olabilir). Normal sekmede aç.</div>'; });
  };
  window.grupIndir = function () {
    var gb = $("gb"); gb.disabled = true;
    try { if (navigator.storage && navigator.storage.persist) navigator.storage.persist(); } catch (e) {}
    var l = SURELER.filter(function (s) { return s.g === NAMAZ && !durumu(s).ok; }), toplam = l.length, k = 0, hatalar = [];
    function sira() {
      if (!l.length) return Promise.resolve();
      var s = l.shift(); k++;
      function yaz(b, t) { if ($("gp")) $("gp").innerHTML = '<div class="bar"><div style="width:' + (100 * ((k - 1 + (t ? b / t : 0)) / toplam)) + '%"></div></div><div class="mut">' + k + "/" + toplam + " · " + s.ad + (t ? " (ses " + b + "/" + t + ")" : "") + "</div>"; }
      yaz(0, 0);
      return core(s.no, function (b, t) { yaz(b, t); }).then(function (r) { if (r.hata) hatalar.push(s.ad + " (" + r.hata + " ses eksik)"); })
        .catch(function (e) { hatalar.push(s.ad); }).then(function () { return dkeys().then(function (kk) { tumKeys = kk; }); }).then(sira);
    }
    sira().then(function () {
      window.indirilenler();
      setTimeout(function () { if ($("gp") && hatalar.length) $("gp").innerHTML = '<div class="msg bad">Tamamlanamayanlar: ' + esc(hatalar.join(", ")) + ". İnternetini kontrol edip tekrar bas.</div>"; }, 150);
    });
  };

  window.sureAc = function (no) {
    S = bul(no); bas.textContent = S.ad;
    audio = audio || new Audio(); durdur();
    el(geri("indirilenler()") + '<div id="ys"><span class="mut">Yükleniyor…</span></div>');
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

  function core(no, prog) {
    var api = "https://api.alquran.cloud/v1/surah/" + no + "/editions/quran-uthmani,tr.diyanet,ar.alafasy", m;
    return fetch(api).then(function (r) { if (!r.ok) throw new Error("Sunucu yanıt vermedi (" + r.status + ")"); return r.json(); }).then(function (j) {
      var d = j.data; if (!d || d.length < 3) throw new Error("Beklenmeyen yanıt");
      m = { ar: d[0].ayahs.map(function (a) { return a.text; }), tr: d[1].ayahs.map(function (a) { return a.text; }), url: d[2].ayahs.map(function (a) { return a.audio; }), tarih: Date.now() };
      return dput(pre(no) + "meta", m);
    }).then(function () { return dkeys(); }).then(function (keys) {
      var var_ = sesAnahtarlari(no, keys), kuyruk = [], toplam = m.url.length, bitti = 0, hata = 0;
      m.url.forEach(function (u, i) { if (u && !var_[i]) kuyruk.push(i); else bitti++; });
      prog(bitti, toplam, hata);
      function is() {
        if (!kuyruk.length) return Promise.resolve();
        var i = kuyruk.shift();
        return fetch(m.url[i]).then(function (r) { if (!r.ok) throw new Error("ses " + r.status); return r.blob(); })
          .then(function (b) { return dput(pre(no) + "a" + i, b); }).then(function () { bitti++; })
          .catch(function () { hata++; }).then(function () { prog(bitti, toplam, hata); return is(); });
      }
      return Promise.all([is(), is(), is()]).then(function () { return { meta: m, hata: hata }; });
    });
  }

  window.sureIndir = function () {
    var no = S.no, btn = $("yi"); btn.disabled = true;
    $("yp").innerHTML = '<div class="mut">Metin ve meal indiriliyor…</div>';
    try { if (navigator.storage && navigator.storage.persist) navigator.storage.persist(); } catch (e) {}
    core(no, function (b, t, h) { if ($("yp")) $("yp").innerHTML = '<div class="bar"><div style="width:' + (100 * b / t) + '%"></div></div><div class="mut">Ses indiriliyor: ' + b + "/" + t + (h ? " · " + h + " hata" : "") + "</div>"; })
      .then(function (r) {
        return dkeys().then(function (k) {
          meta = r.meta; sesli = sesAnahtarlari(no, k); okuyucu();
          if (r.hata && $("yp")) $("yp").innerHTML = '<div class="msg bad">' + r.hata + " ayetin sesi indirilemedi. Metin ve meal hazır, 'Eksik sesleri indir' ile tekrar dene.</div>";
        });
      }).catch(function (e) { if (meta) okuyucu(); else indirEkrani("İndirme başarısız: " + (e && e.message ? e.message : e) + ". İnternet bağlantını kontrol edip tekrar dene."); });
  };

  function okuyucu() {
    P.ys = P.ys || { o: true, m: true };
    var no = S.no, n = meta.ar.length, say = Object.keys(sesli).length, h = '<p><button class="btn alt" id="gvb" style="width:100%" onclick="gvSureTog(' + no + ')">' + (gvListe().indexOf("sure:" + no) >= 0 ? "✅ Günlük görevlerde (çıkarmak için dokun)" : "➕ Günlük göreve ekle") + "</button></p>";
    h += '<div class="box"><b>İndirildi</b> · ' + n + " ayet, " + say + " ses dosyası" + (say < n ? ' <span class="mut">(eksik ses var)</span>' : "") + '<div class="row" style="border:0">' +
      '<label class="chk"><input type="checkbox" id="yo" ' + (P.ys.o ? "checked" : "") + ' onchange="sureAyar()"> Okunuş</label>' +
      '<label class="chk"><input type="checkbox" id="ym" ' + (P.ys.m ? "checked" : "") + ' onchange="sureAyar()"> Meal</label></div>' +
      '<button class="btn" onclick="sureCal(0,true)">▶ Baştan sırayla çal</button> <button class="btn alt" onclick="sureDur()">⏹ Durdur</button>' +
      (say < n ? ' <button class="btn alt" id="yi" onclick="sureIndir()">Eksik sesleri indir</button>' : "") + '<div id="yp"></div></div>';
    if (no !== 1) h += '<div class="box c">' + ar("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", 1.8, "c") + '<div class="mut yo">' + esc(okunus("بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", 1, 1)) + "</div></div>";
    for (var i = 0; i < n; i++) {
      var t = meta.ar[i];
      if (i === 0) { var p = t.split(/\s+/).filter(Boolean); if (p.length > 4 && p[0] === "بِسْمِ") t = p.slice(4).join(" "); }
      h += '<div class="box yk" id="y' + i + '"><div class="yh"><span class="yn">' + (i + 1) + "</span>" + (sesli[i] ? '<button class="pl" onclick="sureCal(' + i + ',false)" aria-label="Dinle">▶</button>' : '<span class="mut">ses yok</span>') + "</div>" +
        '<div class="ap">' + ar(t, 1.9, "c") + '</div><div class="yo">' + esc(okunus(meta.ar[i], no, i + 1)) + '</div><div class="mut ym">' + esc(meta.tr[i] || "") + "</div></div>";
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
  window.sureTog = function () { if (!audio || cur < 0) return; if (audio.paused) audio.play(); else audio.pause(); };
  window.sureOnce = function () { if (cur > 0) window.sureCal(cur - 1, sirali); };
  window.sureSonra = function () { if (cur >= 0 && cur + 1 < meta.ar.length) window.sureCal(cur + 1, sirali); };
  var nxt = null;
  function onbellekTemizle() { if (nxt && nxt.url) URL.revokeObjectURL(nxt.url); nxt = null; }
  function sonrakiniHazirla(i) {
    var j = i + 1; if (!meta || j >= meta.ar.length || !sesli[j] || (nxt && nxt.i === j)) return;
    onbellekTemizle(); var k = { i: j, url: null }; nxt = k;
    dget(pre(S.no) + "a" + j).then(function (b) { if (b && nxt === k) k.url = URL.createObjectURL(b); }).catch(function () {});
  }
  window.sureCal = function (i, seri) {
    sirali = !!seri;
    if (!sesli[i]) { if (sirali && i + 1 < meta.ar.length) return window.sureCal(i + 1, true); return; }
    function cal(url) {
      if (curUrl && curUrl !== url) URL.revokeObjectURL(curUrl);
      curUrl = url; audio.src = url; cur = i; isaret();
      var e = $("y" + i); if (e && e.scrollIntoView) e.scrollIntoView({ block: "center", behavior: "smooth" });
      audio.onplay = audio.onpause = function () { isaret(); };
      audio.onended = function () { if (sirali && cur + 1 < meta.ar.length) window.sureCal(cur + 1, true); else { cur = -1; isaret(); } };
      var p = audio.play(); sonrakiniHazirla(i); return p;
    }
    if (nxt && nxt.i === i && nxt.url) { var u = nxt.url; nxt = null; return Promise.resolve(cal(u)).catch(function () {}); }
    dget(pre(S.no) + "a" + i).then(function (b) {
      if (!b) return;
      return cal(URL.createObjectURL(b));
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
