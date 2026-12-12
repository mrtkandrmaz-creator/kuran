// app.py içindeki okunuş motorunun JavaScript karşılığı (çevrimdışı Yâsîn için).
// Değişiklik yapılırsa app.py ile aynı tutulmalıdır.
"use strict";
(function () {
  var F = "َ", K = "ِ", D = "ُ", SK = "ْ", SK2 = "ۡ", SH = "ّ";
  var TF = "ً", TK = "ٍ", TD = "ٌ", DG = "ٰ", SW = "ۥ", SY = "ۦ", MD = "ٓ";
  var SILENT = ["۟", "۠"];
  var HAM = "ءأإؤئ";
  var CONS = {"ب": "b", "ت": "t", "ث": "s", "ج": "c", "ح": "h", "خ": "h", "د": "d", "ذ": "z", "ر": "r", "ز": "z",
    "س": "s", "ش": "ş", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "'", "غ": "g", "ف": "f", "ق": "k",
    "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "و": "v", "ي": "y", "ة": "t",
    "ء": "'", "أ": "'", "إ": "'", "ؤ": "'", "ئ": "'"};
  var THICK = "خصضطظغق", SEMI = "رعح";
  var EXTRA = "اىٱآـ";
  var MARKS = [F, K, D, SK, SK2, SH, TF, TK, TD, DG, SW, SY, MD].concat(SILENT);
  var LONG = {f: "â", k: "î", d: "û"};
  var MUK = {"يس": "Yâ-sîn", "الم": "Elif-lâm-mîm", "حم": "Hâ-mîm", "طه": "Tâ-hâ"};
  function isLetter(ch) { return CONS[ch] !== undefined || EXTRA.indexOf(ch) >= 0; }
  function inS(s, ch) { return s.indexOf(ch) >= 0; }
  function has(m, ch) { return m.indexOf(ch) >= 0; }
  function parse(w) {
    var ent = [];
    for (var q = 0; q < w.length; q++) {
      var ch = w[q];
      if (isLetter(ch)) ent.push([ch, []]);
      else if (MARKS.indexOf(ch) >= 0 && ent.length) { var mm = ent[ent.length - 1][1], x = ch === SK2 ? SK : ch; if (mm.indexOf(x) < 0) mm.push(x); }
    }
    return ent;
  }
  function discard(m, ch) { var i = m.indexOf(ch); if (i >= 0) m.splice(i, 1); }
  function kind(m) {
    if (has(m, TF)) return "tf"; if (has(m, TK)) return "tk"; if (has(m, TD)) return "td";
    if (has(m, F)) return "f"; if (has(m, K)) return "k"; if (has(m, D)) return "d";
    return null;
  }
  function kelime(ent, ayetBasi, ayetSonu) {
    var out = [], n = ent.length, vowpos = null, prev = null, tanpos = null, allahA = false, bas = true, i = 0;
    while (i < n) {
      var c = ent[i][0], m = ent[i][1];
      if (c === "ٱ") {
        if (i + 1 < n && ent[i + 1][0] === "ل" && has(ent[i + 1][1], SH)) {
          out.push((i === 0 && ayetBasi ? "e" : "") + "l-");
          discard(ent[i + 1][1], SH); i += 1; prev = null; continue;
        }
        if (i + 1 < n && ent[i + 1][0] === "ل") {
          var n3 = i + 2 < n ? ent[i + 2] : null;
          if (n3 && has(n3[1], SH) && inS("تثدذرزسشصضطظلن", n3[0])) {
            if (n3[0] === "ل" && i + 3 < n && ent[i + 3][0] === "ه") out.push(i === 0 && ayetBasi ? "A" : "");
            else { out.push((i === 0 && ayetBasi ? "e" : "") + CONS[n3[0]] + "-"); discard(n3[1], SH); }
          } else out.push(i === 0 && ayetBasi ? "el-" : "l-");
          i += 2; prev = null; continue;
        }
        if (i === 0 && ayetBasi) { var nx = i + 2 < n ? ent[i + 2] : null; out.push(nx && has(nx[1], D) ? "u" : "i"); }
        i += 1; continue;
      }
      if (c === "ا") {
        if (SILENT.some(function (x) { return has(m, x); })) { /* sessiz */ }
        else if (prev === "f" && vowpos !== null) out[vowpos] = "â";
        else if (kind(m) && i === 0) out.push({f: "e", k: "i", d: "u"}[kind(m)] || "");
        i += 1; continue;
      }
      if (c === "آ") {
        if (prev === "f" && vowpos !== null) out[vowpos] = "â"; else out.push((bas ? "" : "'") + "â");
        prev = null; i += 1; continue;
      }
      if (c === "ـ") {
        if (has(m, DG)) { if ((prev === "f" || prev === "k" || prev === "d") && vowpos !== null) out[vowpos] = LONG[prev]; else out.push("â"); }
        i += 1; continue;
      }
      if (c === "ى") {
        if ((prev === "f" || prev === "k") && vowpos !== null && !(kind(m) || has(m, SH))) { out[vowpos] = LONG[prev]; i += 1; continue; }
      }
      var plain = ![F, K, D, SK, SH, TF, TK, TD, DG].some(function (x) { return has(m, x); });
      if (c === "و" && plain && prev === "d" && vowpos !== null && !has(m, SW)) { out[vowpos] = "û"; i += 1; continue; }
      if (c === "ي" && plain && prev === "k" && vowpos !== null) { out[vowpos] = "î"; i += 1; continue; }
      var k = kind(m), c0 = CONS[c] !== undefined ? CONS[c] : "y";
      if (inS(HAM, c) || c === "ع") {
        if (bas) c0 = "";
        else if (i === 1 && inS("وف", ent[0][0]) && has(ent[0][1], F) && inS(HAM, c)) { out.push(" "); c0 = ""; }
      }
      if (c === "ل" && i > 0 && inS("لٱ", ent[i - 1][0]) && has(m, SH) && (k === "f" || has(m, DG)) && i + 1 < n && ent[i + 1][0] === "ه") {
        out.push("llâ"); bas = false; vowpos = null; prev = null; allahA = true; i += 1; continue;
      }
      var dbl = has(m, SH) && i !== 0;
      out.push(dbl ? c0 + c0 : c0);
      bas = false;
      var nxtThick = false;
      for (var j = i + 1; j < n; j++) { if (CONS[ent[j][0]] !== undefined) { nxtThick = inS(THICK, ent[j][0]); break; } }
      var base = k ? k.slice(-1) : null, vow = null;
      if (k === "f" || k === "tf" || (k === null && has(m, DG))) {
        if (inS(HAM, c)) vow = "e";
        else if (c === "ه" && allahA) vow = "a";
        else vow = (inS(THICK, c) || inS(SEMI, c) || nxtThick) ? "a" : "e";
        base = "f";
      } else if (k === "k" || k === "tk") vow = inS(THICK, c) ? "ı" : "i";
      else if (k === "d" || k === "td") vow = (inS(THICK, c) || inS(SEMI, c) || inS(HAM, c) || (c === "ه" && allahA)) ? "u" : "ü";
      allahA = false;
      if (vow !== null) {
        if (k && k[0] === "t") { out.push(vow + "n"); tanpos = out.length - 1; vowpos = null; }
        else {
          if (has(m, DG)) vow = "â"; else if (has(m, SW)) vow = "û"; else if (has(m, SY)) vow = "î";
          out.push(vow); vowpos = out.length - 1;
        }
        prev = (k && k[0] === "t") ? k : base;
      } else { prev = null; vowpos = null; }
      i += 1;
    }
    if (ayetSonu) {
      if (tanpos !== null && tanpos === out.length - 1) out.pop();
      else if (vowpos !== null && vowpos === out.length - 1 && ["a", "e", "i", "ı", "u", "ü"].indexOf(out[vowpos]) >= 0) out.pop();
    }
    return out.join("");
  }
  function stripBesmele(text, sure, ayet) {
    if (ayet === 1 && sure !== 1 && sure !== 9) { var p = text.split(/\s+/).filter(Boolean); if (p.length > 4) return p.slice(4).join(" "); }
    return text;
  }
  window.okunus = function (text, sure, ayet) {
    if (sure) text = stripBesmele(text, sure, ayet);
    var sade = text.replace(/ٱ/g, "ا").split("").filter(isLetter).join("");
    if (MUK[sade]) return MUK[sade];
    var kel = text.split(/\s+/).filter(Boolean), parca = [];
    kel.forEach(function (w, wi) {
      var ent = parse(w); if (!ent.length) return;
      var s = kelime(ent, wi === 0, wi === kel.length - 1);
      if (parca.length && ent[0][0] === "ٱ") parca[parca.length - 1] += "'" + s; else parca.push(s);
    });
    var r = parca.join(" ").replace(/  /g, " ").trim();
    var ilk = r.slice(0, 1) === "i" ? "İ" : r.slice(0, 1).toUpperCase();
    return ilk + r.slice(1);
  };
})();
