# Kur'an'ı Anlıyorum: cüz başına konuya uygun, basit düz (flat) SVG sahneler. Tuval 540x200.
def _c(x, y, r, f, o=1): return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{f}" opacity="{o}"/>'
def _r(x, y, w, h, f, rx=0, o=1): return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{f}" opacity="{o}"/>'
def _p(d, f, o=1): return f'<path d="{d}" fill="{f}" opacity="{o}"/>'
def _l(d, s, w=3, o=1): return f'<path d="{d}" fill="none" stroke="{s}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round" opacity="{o}"/>'

def sun(x, y, r=22, f="#ffd166", rays=True):
    h = _c(x, y, r, f)
    if rays:
        import math
        for i in range(12):
            a = math.radians(i * 30); h += _l(f"M{x+math.cos(a)*(r+6):.1f} {y+math.sin(a)*(r+6):.1f}L{x+math.cos(a)*(r+16):.1f} {y+math.sin(a)*(r+16):.1f}", f, 3, .8)
    return h
def moon(x, y, r=20, f="#fff3c4", bg="#0b1d3a"): return _c(x, y, r, f) + _c(x + r * .45, y - r * .2, r * .85, bg)
def stars(pts, f="#fff6d6"):
    return "".join(_p(f"M{x} {y-s}L{x+s*.3} {y-s*.3}L{x+s} {y}L{x+s*.3} {y+s*.3}L{x} {y+s}L{x-s*.3} {y+s*.3}L{x-s} {y}L{x-s*.3} {y-s*.3}Z", f, .95) for x, y, s in pts)
def hills(c1, c2, y=150):
    return _p(f"M0 {y}Q90 {y-40} 190 {y-10}T380 {y-12}T540 {y-30}V200H0Z", c1) + _p(f"M0 {y+20}Q130 {y-10} 270 {y+14}T540 {y+6}V200H0Z", c2)
def mount(c, x=0, y=170, s=1):
    return _p(f"M{x} {y}L{x+70*s} {y-90*s}L{x+120*s} {y-40*s}L{x+170*s} {y-110*s}L{x+260*s} {y}Z", c) + _p(f"M{x+170*s} {y-110*s}L{x+150*s} {y-80*s}L{x+170*s} {y-70*s}L{x+190*s} {y-84*s}Z", "#fff", .85)
def kaaba(x, y, s=1):
    return _r(x - 34*s, y - 46*s, 68*s, 46*s, "#1c1c22") + _r(x - 34*s, y - 36*s, 68*s, 5*s, "#d4af37") + _r(x - 8*s, y - 30*s, 14*s, 30*s, "#d4af37", 2)
def mosque(x, y, s=1, f="#f4efe0"):
    return (_r(x - 30*s, y - 34*s, 60*s, 34*s, f) + _p(f"M{x-30*s} {y-34*s}Q{x} {y-78*s} {x+30*s} {y-34*s}Z", f) + _r(x + 34*s, y - 70*s, 8*s, 70*s, f)
            + _p(f"M{x+33*s} {y-70*s}L{x+38*s} {y-86*s}L{x+43*s} {y-70*s}Z", f) + _r(x - 42*s, y - 60*s, 8*s, 60*s, f) + _p(f"M{x-43*s} {y-60*s}L{x-38*s} {y-76*s}L{x-33*s} {y-60*s}Z", f))
def palm(x, y, s=1, c="#2f7d4f"):
    h = _l(f"M{x} {y}Q{x+6*s} {y-30*s} {x+2*s} {y-60*s}", "#7a5230", 5*s)
    for a, b in ((-34, -10), (-26, -34), (4, -42), (30, -30), (36, -8)):
        h += _l(f"M{x+2*s} {y-60*s}Q{x+(a)*s} {y-72*s+b*.3*s} {x+a*1.5*s} {y-52*s+b*s*.4}", c, 4*s)
    return h
def tree(x, y, s=1, c="#3d9a5f"):
    return _r(x - 5*s, y - 30*s, 10*s, 30*s, "#7a5230") + _c(x, y - 44*s, 26*s, c) + _c(x - 16*s, y - 34*s, 16*s, c) + _c(x + 16*s, y - 34*s, 16*s, c)
def cloud(x, y, s=1, f="#fff", o=.95):
    return _c(x, y, 16*s, f, o) + _c(x + 18*s, y - 8*s, 20*s, f, o) + _c(x + 40*s, y, 16*s, f, o) + _r(x, y, 40*s, 16*s, f, 0, o)
def waves(y, c="#2b7bb9", o=1):
    return _p(f"M0 {y}Q30 {y-14} 60 {y}T120 {y}T180 {y}T240 {y}T300 {y}T360 {y}T420 {y}T480 {y}T540 {y}V200H0Z", c, o)
def book(x, y, s=1, c="#fdf6e3"):
    return (_p(f"M{x} {y}Q{x-30*s} {y-12*s} {x-64*s} {y-6*s}V{y+40*s}Q{x-30*s} {y+34*s} {x} {y+46*s}Z", c) + _p(f"M{x} {y}Q{x+30*s} {y-12*s} {x+64*s} {y-6*s}V{y+40*s}Q{x+30*s} {y+34*s} {x} {y+46*s}Z", "#efe3c2")
            + "".join(_l(f"M{x-54*s} {y+(6+i*9)*s}Q{x-30*s} {y+(0+i*9)*s} {x-8*s} {y+(8+i*9)*s}", "#a58b55", 1.5, .7) for i in range(3)) + "".join(_l(f"M{x+8*s} {y+(8+i*9)*s}Q{x+30*s} {y+(0+i*9)*s} {x+54*s} {y+(6+i*9)*s}", "#a58b55", 1.5, .7) for i in range(3)))
def scale(x, y, s=1, c="#f6d365"):
    return (_r(x - 3*s, y - 50*s, 6*s, 60*s, c) + _r(x - 22*s, y + 8*s, 44*s, 6*s, c, 3) + _l(f"M{x-48*s} {y-40*s}L{x+48*s} {y-40*s}", c, 4*s)
            + _l(f"M{x-48*s} {y-40*s}L{x-62*s} {y-8*s}M{x-48*s} {y-40*s}L{x-34*s} {y-8*s}M{x+48*s} {y-40*s}L{x+34*s} {y-8*s}M{x+48*s} {y-40*s}L{x+62*s} {y-8*s}", c, 2) + _p(f"M{x-64*s} {y-8*s}H{x-32*s}Q{x-48*s} {y+10*s} {x-64*s} {y-8*s}Z", c) + _p(f"M{x+32*s} {y-8*s}H{x+64*s}Q{x+48*s} {y+10*s} {x+32*s} {y-8*s}Z", c))
def person(x, y, s=1, c="#f4c6a0", b="#2b7bb9"):
    return _c(x, y - 36*s, 8*s, c) + _p(f"M{x-10*s} {y}V{y-26*s}Q{x} {y-34*s} {x+10*s} {y-26*s}V{y}Z", b)
def dove(x, y, s=1, c="#fff"):
    return _p(f"M{x} {y}Q{x+14*s} {y-18*s} {x+34*s} {y-12*s}Q{x+24*s} {y-4*s} {x+16*s} {y+2*s}Q{x+26*s} {y+14*s} {x+4*s} {y+10*s}Q{x-12*s} {y+8*s} {x-22*s} {y-6*s}Q{x-10*s} {y-2*s} {x} {y}Z", c) + _c(x + 30*s, y - 12*s, 3*s, c)
def camel(x, y, s=1, c="#c9954f"):
    return (_l(f"M{x-22*s} {y-26*s}V{y}M{x-10*s} {y-26*s}V{y}M{x+14*s} {y-26*s}V{y}M{x+26*s} {y-26*s}V{y}", "#a9763a", 6*s)
            + f'<ellipse cx="{x}" cy="{y-36*s}" rx="{38*s}" ry="{17*s}" fill="{c}"/>' + _c(x - 10*s, y - 58*s, 13*s, c)
            + _l(f"M{x+28*s} {y-44*s}Q{x+44*s} {y-60*s} {x+46*s} {y-78*s}", c, 10*s) + f'<ellipse cx="{x+54*s}" cy="{y-80*s}" rx="{12*s}" ry="{7*s}" fill="{c}"/>'
            + _l(f"M{x-38*s} {y-40*s}Q{x-50*s} {y-30*s} {x-46*s} {y-18*s}", "#a9763a", 4*s) + _c(x + 56*s, y - 83*s, 2*s, "#222"))
def bee(x, y, s=1):
    return _c(x, y, 9*s, "#ffcf33") + _r(x - 2*s, y - 9*s, 4*s, 18*s, "#3a2a10") + _c(x - 4*s, y - 12*s, 7*s, "#fff", .8) + _c(x + 4*s, y - 12*s, 7*s, "#fff", .8)
def hexa(x, y, r, f, o=1):
    import math
    return _p("M" + "L".join(f"{x+r*math.cos(math.radians(60*i+30)):.1f} {y+r*math.sin(math.radians(60*i+30)):.1f}" for i in range(6)) + "Z", f, o)
def lantern(x, y, s=1):
    return _l(f"M{x} {y-50*s}V{y-30*s}", "#d4af37", 3) + _r(x - 14*s, y - 30*s, 28*s, 44*s, "#ffcf66", 6) + _r(x - 18*s, y - 34*s, 36*s, 7*s, "#b8860b", 3) + _r(x - 18*s, y + 10*s, 36*s, 7*s, "#b8860b", 3) + _c(x, y - 8*s, 22*s, "#ffe9a8", .35)
def rose(x, y, s=1, c="#d6336c"):
    return _l(f"M{x} {y}V{y+40*s}", "#2f7d4f", 3) + _c(x, y, 14*s, c) + _c(x, y, 9*s, "#f06595") + _c(x, y, 4*s, c) + _p(f"M{x} {y+26*s}Q{x+20*s} {y+14*s} {x+22*s} {y+26*s}Q{x+10*s} {y+34*s} {x} {y+26*s}Z", "#2f7d4f")
def whale(x, y, s=1, c="#4d6b88"):
    return _p(f"M{x-60*s} {y}Q{x-30*s} {y-44*s} {x+30*s} {y-24*s}Q{x+60*s} {y-12*s} {x+74*s} {y-38*s}Q{x+76*s} {y-10*s} {x+60*s} {y+10*s}Q{x} {y+30*s} {x-60*s} {y}Z", c) + _c(x - 38*s, y - 10*s, 3*s, "#fff") + _l(f"M{x-20*s} {y-30*s}V{y-50*s}M{x-20*s} {y-50*s}l-8 -8M{x-20*s} {y-50*s}l8 -8", "#bfe3ff", 3)
def ship(x, y, s=1):
    return _p(f"M{x-50*s} {y}H{x+50*s}L{x+36*s} {y+20*s}H{x-36*s}Z", "#8a5a2b") + _r(x - 2*s, y - 56*s, 4*s, 56*s, "#5a3a1a") + _p(f"M{x+4*s} {y-52*s}Q{x+40*s} {y-30*s} {x+4*s} {y-6*s}Z", "#fff") + _p(f"M{x-4*s} {y-46*s}Q{x-30*s} {y-30*s} {x-4*s} {y-12*s}Z", "#f3e3c3")
def well(x, y, s=1):
    return _r(x - 26*s, y - 24*s, 52*s, 24*s, "#9aa0a6", 3) + _r(x - 24*s, y - 30*s, 48*s, 8*s, "#6c7378", 3) + _l(f"M{x-24*s} {y-30*s}V{y-62*s}M{x+24*s} {y-30*s}V{y-62*s}M{x-28*s} {y-62*s}H{x+28*s}", "#7a5230", 4)
def cave(x, y, s=1, c="#5b5660"):
    return _p(f"M{x-80*s} {y}Q{x-70*s} {y-70*s} {x} {y-76*s}Q{x+70*s} {y-70*s} {x+80*s} {y}Z", c) + _p(f"M{x-38*s} {y}Q{x-34*s} {y-40*s} {x} {y-44*s}Q{x+34*s} {y-40*s} {x+38*s} {y}Z", "#15131a")
def flame(x, y, s=1):
    return _p(f"M{x} {y}Q{x-22*s} {y-20*s} {x-8*s} {y-46*s}Q{x-6*s} {y-34*s} {x+2*s} {y-30*s}Q{x} {y-56*s} {x+14*s} {y-62*s}Q{x+30*s} {y-30*s} {x+22*s} {y-14*s}Q{x+14*s} {y} {x} {y}Z", "#ff7a2f") + _p(f"M{x} {y}Q{x-10*s} {y-10*s} {x} {y-24*s}Q{x+14*s} {y-12*s} {x} {y}Z", "#ffd166")
def bubble(x, y, w, h, f="#fff", o=.95):
    return _r(x, y, w, h, f, 12, o) + _p(f"M{x+16} {y+h}L{x+10} {y+h+14}L{x+30} {y+h}Z", f, o)
def beads(x, y, n=9, r=7, f="#f6d365"):
    import math
    return "".join(_c(x + 46 * math.cos(math.radians(i * 360 / n)), y + 46 * math.sin(math.radians(i * 360 / n)), r, f) for i in range(n)) + _c(x, y + 62, 9, "#d4af37") + _l(f"M{x} {y+46}V{y+54}", "#d4af37", 2)
def tent(x, y, s=1, c="#e8d9b5"):
    return _p(f"M{x-40*s} {y}L{x} {y-46*s}L{x+40*s} {y}Z", c) + _p(f"M{x-8*s} {y}L{x} {y-24*s}L{x+8*s} {y}Z", "#8a6a3b")
def door(x, y, s=1):
    return _p(f"M{x-28*s} {y}V{y-52*s}Q{x} {y-84*s} {x+28*s} {y-52*s}V{y}Z", "#b8860b") + _p(f"M{x-20*s} {y}V{y-50*s}Q{x} {y-74*s} {x+20*s} {y-50*s}V{y}Z", "#fffbe8")
def throne(x, y, s=1):
    return _c(x, y, 40*s, "#ffe9a8", .3) + _c(x, y, 28*s, "#ffd166") + _c(x, y, 18*s, "#fff3c4") + _l(f"M{x-14*s} {y+30*s}H{x+14*s}", "#d4af37", 4)
def coins(x, y):
    return "".join(_c(x + i * 14, y - (i % 2) * 8, 9, "#ffd166") + _c(x + i * 14, y - (i % 2) * 8, 5, "#f2b134") for i in range(5))
def bird(x, y, s=1, c="#f2c94c"):
    return _p(f"M{x-14*s} {y}Q{x} {y-16*s} {x+14*s} {y-4*s}L{x+24*s} {y-8*s}L{x+16*s} {y+2*s}Q{x} {y+16*s} {x-14*s} {y}Z", c) + _p(f"M{x-14*s} {y}L{x-26*s} {y+8*s}L{x-12*s} {y+4*s}Z", c)

# cüz -> (gökyüzü üst, gökyüzü alt, sahne fonksiyonu)
def _s(n):
    N = "#0b1d3a"
    if n == 1:  return ("#ffd9a0", "#fff1d6", lambda: sun(110, 74, 24) + hills("#7fb685", "#5a9a6a", 150) + book(360, 96, 1.5) + kaaba(470, 150, .9))
    if n == 2:  return (N, "#2b4a7a", lambda: stars([(70, 40, 7), (150, 70, 5), (260, 34, 6), (410, 52, 5)]) + moon(450, 54, 20, bg="#16305c") + hills("#27406a", "#1d3157", 160) + kaaba(340, 170, 1.3))
    if n == 3:  return ("#3a2a6b", "#8a6bd1", lambda: throne(190, 90, 1.6) + coins(330, 150) + hills("#5b3f9a", "#46327d", 170))
    if n == 4:  return ("#cfe8ff", "#f6fbff", lambda: cloud(80, 50) + hills("#8fcf9a", "#6fb67f", 150) + person(190, 170, 1.4, b="#2b7bb9") + person(240, 170, 1.4, b="#d6336c") + person(290, 170, 1.4, b="#2f9e6b") + mosque(430, 150, 1))
    if n == 5:  return ("#dbe7f5", "#f5f8fc", lambda: hills("#a9c1de", "#8fabcd", 160) + scale(270, 110, 1.5, "#b8860b") + _p("M420 70H470V110Q445 140 420 110Z", "#2b4a7a"))
    if n == 6:  return ("#fde7c2", "#fff6e5", lambda: hills("#e2c791", "#d1b37a", 160) + book(170, 96, 1.2) + _r(330, 130, 150, 12, "#8a5a2b") + _c(370, 120, 14, "#e55039") + _c(420, 122, 12, "#f0b429") + _p("M440 112H470V130H440Z", "#f3e3c3"))
    if n == 7:  return (N, "#27407a", lambda: stars([(60, 40, 8), (130, 76, 5), (210, 36, 7), (300, 60, 6), (380, 30, 5), (470, 70, 8), (500, 34, 5)]) + moon(420, 60, 16, bg="#1a2f60") + mount("#1b2c52", 40, 190, 1.4) + _c(120, 120, 5, "#fff"))
    if n == 8:  return ("#ffd9a0", "#ffeec9", lambda: sun(440, 60, 26) + _p("M0 160Q90 120 180 156T360 150T540 140V200H0Z", "#e3b765") + _p("M0 180Q120 150 260 176T540 168V200H0Z", "#d19c4a") + camel(240, 160, 1.6))
    if n == 9:  return ("#9fd7ff", "#e6f6ff", lambda: _p("M0 40H200V200H0Z", "#2b7bb9") + _p("M340 40H540V200H340Z", "#2b7bb9") + _p("M200 200L215 40H325L340 200Z", "#d9b87a") + _l("M270 60V150", "#8a5a2b", 5) + _l("M262 60H278", "#8a5a2b", 5) + dove(272, 40, 0))
    if n == 10: return ("#cfe8ff", "#fff3d6", lambda: sun(90, 62, 20) + hills("#e2c791", "#cfae70", 160) + tent(180, 168, 1.1) + tent(380, 170, 1.3) + dove(290, 80, 1.5) + _l("M300 88Q320 100 340 92", "#4c9a52", 4))
    if n == 11: return ("#9fd7ff", "#d7f0ff", lambda: cloud(90, 46) + waves(110, "#3a8ccf") + waves(138, "#2b7bb9") + whale(280, 128, 1.3) + waves(168, "#1f6aa5"))
    if n == 12: return ("#bfe3ff", "#f4fbff", lambda: waves(150, "#2b7bb9") + ship(150, 140, 1.2) + hills("#e3c36b", "#caa74e", 190) + stars([(330, 50, 6), (360, 70, 5), (390, 44, 6), (420, 66, 5), (450, 40, 6)], "#f6c445") + sun(480, 92, 12) + moon(300, 96, 10, bg="#d7f0ff"))
    if n == 13: return ("#e8d7ff", "#fff6e8", lambda: hills("#c9e3b1", "#a9d18e", 160) + tree(170, 170, 1.4) + _p("M350 130H450L440 100L420 116L400 90L380 116L360 100Z", "#f2c94c") + _r(350, 130, 100, 30, "#d4af37", 3) + _c(400, 145, 6, "#d6336c"))
    if n == 14: return ("#fff2c9", "#fffaf0", lambda: hills("#cfe3a0", "#a9cc78", 170) + "".join(hexa(230 + c * 36 + (r % 2) * 18, 70 + r * 32, 18, "#f2b134" if (c + r) % 2 else "#ffcf5a") for r in range(3) for c in range(5)) + bee(160, 70, 1.6) + bee(450, 150, 1.2) + rose(80, 130, 1, "#f06595"))
    if n == 15: return (N, "#324f8f", lambda: stars([(60, 40, 6), (140, 64, 5), (240, 36, 7), (470, 50, 5)]) + moon(120, 76, 22, bg="#1b2f64") + _p("M130 100Q270 20 400 120", "#ffe9a8", .0) + _l("M150 90Q280 30 400 120", "#ffe9a8", 3, .6) + mosque(410, 170, 1.4, "#f4efe0") + _p("M360 172Q410 120 460 172Z", "#f6d365", .0) + hills("#1d3157", "#142447", 180))
    if n == 16: return ("#ffd2a8", "#fff0dd", lambda: mount("#9b6b4a", 260, 190, 1.2) + hills("#c9a06a", "#b08a54", 175) + cave(120, 172, 1.2) + flame(400, 130, 1.4) + _c(400, 140, 34, "#ffb347", .25))
    if n == 17: return ("#fff1d6", "#ffffff", lambda: "".join(_c(270 + 110 * __import__('math').cos(__import__('math').radians(a)), 130 + 28 * __import__('math').sin(__import__('math').radians(a)), 7, "#2f9e6b") for a in range(0, 360, 20)) + kaaba(270, 134, 1.5) + hills("#e6d3a3", "#d6bf86", 180))
    if n == 18: return ("#201a3d", "#4a3d8f", lambda: stars([(70, 44, 6), (460, 40, 7), (380, 80, 5)]) + lantern(150, 100, 1.6) + lantern(390, 90, 1.2) + mosque(270, 180, 1.2, "#2e2557") + hills("#2e2557", "#251e48", 190))
    if n == 19: return ("#d7f5e3", "#f6fff9", lambda: hills("#9fd9a8", "#7cc48b", 160) + tree(90, 170, 1.2) + tree(430, 172, 1.4, "#2f9e6b") + bird(250, 80, 1.8) + _l("M170 130Q260 170 340 140", "#d9b87a", 6, .8) + stars([(300, 50, 4)], "#fff"))
    if n == 20: return ("#ffd9a0", "#fff0d6", lambda: sun(90, 60, 20) + hills("#e3c36b", "#d3ad4e", 165) + well(210, 160, 1.5) + palm(330, 170, 1.3) + _p("M410 150H470L462 120H418Z", "#8a5a2b") + _c(440, 118, 10, "#4cc9f0"))
    if n == 21: return ("#9cb7d6", "#dfeaf5", lambda: cloud(100, 54, 1.4, "#fff") + cloud(300, 40, 1.4, "#eef2f7") + "".join(_l(f"M{x} 90l-6 18", "#4c8fd0", 3) for x in range(120, 480, 28)) + hills("#8fcf9a", "#6fb67f", 165) + "".join(_l(f"M{x} 170V150", "#2f7d4f", 3) + _c(x, 146, 6, "#6fcf8a") for x in (150, 230, 310, 390, 450)))
    if n == 22: return ("#ffe0ec", "#fff8fb", lambda: hills("#d2e6a6", "#b7d27f", 165) + rose(130, 110, 1.6) + rose(210, 124, 1.2, "#e64980") + "".join(_l(f"M{x} 175V135", "#d4af37", 3) + _p(f"M{x} 135l-6 -14l6 -4l6 4z", "#f2c94c") for x in (320, 350, 380, 410, 440)))
    if n == 23: return ("#2b3a67", "#ffb870", lambda: stars([(80, 40, 5), (200, 30, 6), (440, 46, 5)]) + sun(270, 128, 40, "#ffd166", False) + hills("#6b4f3a", "#4d3829", 160) + _l("M120 168Q150 150 150 130", "#6fcf8a", 4) + _p("M150 130Q130 120 126 106Q146 108 150 130Z", "#6fcf8a") + _p("M150 134Q170 124 174 110Q154 112 150 134Z", "#6fcf8a"))
    if n == 24: return ("#fff1c9", "#ffffff", lambda: "".join(_l(f"M270 150L{270 + 260 * __import__('math').cos(__import__('math').radians(a)):.0f} {150 + 260 * __import__('math').sin(__import__('math').radians(a)):.0f}", "#ffe08a", 8, .35) for a in range(-170, -9, 16)) + door(270, 175, 1.7) + dove(130, 70, 1.4) + hills("#cfe3a0", "#b6d17f", 188))
    if n == 25: return ("#d7ecff", "#f6fbff", lambda: _c(270, 150, 60, "#2b7bb9") + _p("M240 120Q270 110 290 130Q300 150 270 160Q250 150 240 120Z", "#4cae6a") + _p("M280 160Q310 150 320 172Q300 196 280 180Z", "#4cae6a") + bubble(70, 36, 110, 46, "#fff") + _r(86, 52, 78, 5, "#2b7bb9", 2) + _r(86, 64, 54, 5, "#9ab", 2) + bubble(370, 50, 110, 46, "#ffe9a8") + _r(386, 66, 78, 5, "#b8860b", 2) + _r(386, 78, 54, 5, "#b99", 2))
    if n == 26: return ("#ffd9a0", "#fff0d9", lambda: moon(110, 60, 18, "#fff3c4", "#ffe3b3") + _p("M0 150Q80 100 170 148T330 140T540 130V200H0Z", "#e8c47a") + _p("M0 180Q140 130 280 172T540 160V200H0Z", "#d3a75a") + dove(300, 80, 1.5) + person(400, 170, 1.4, b="#2f9e6b") + person(440, 170, 1.4, b="#2b7bb9"))
    if n == 27: return ("#bfe3ff", "#eaf7ff", lambda: _l("M60 60Q120 30 180 60T300 60", "#fff", 5) + _l("M80 90Q140 62 200 90T320 90", "#fff", 5, .8) + waves(140, "#3a8ccf") + waves(166, "#2b7bb9") + _c(430, 70, 30, "#8d99a6") + _c(430, 70, 12, "#bfe3ff") + "".join(_r(428, 34, 4, 10, "#8d99a6") for _ in (0,)) + rose(120, 140, 1.1, "#e64980"))
    if n == 28: return ("#e3f0ff", "#fffaf0", lambda: hills("#a9d18e", "#8cc072", 160) + "".join(_r(60 + i * 70, 112 - (i % 2) * 14, 48, 48 + (i % 2) * 14, "#f4efe0") + _p(f"M{54 + i*70} {112-(i%2)*14}L{84+i*70} {88-(i%2)*14}L{114+i*70} {112-(i%2)*14}Z", "#c0562f") + _r(78 + i * 70, 134, 12, 26, "#8a5a2b") for i in range(4)) + beads(450, 76, 9, 6))
    if n == 29: return (N, "#1c2f66", lambda: stars([(60, 30, 6), (150, 52, 4), (240, 26, 5), (330, 48, 6), (420, 30, 4), (490, 60, 6), (110, 96, 4), (390, 100, 5)]) + "".join(_l(f"M{150-i*18} 150Q270 {40+i*22} {390+i*18} 150", "#ffe9a8", 3, .65 - i * .12) for i in range(4)) + moon(100, 60, 18, bg="#16295a") + kaaba(270, 188, 1.1))
    return ("#ffd9a0", "#fff4dc", lambda: sun(270, 112, 36) + hills("#9fd9a8", "#7cc48b", 160) + beads(110, 70, 9, 6) + _p("M410 70Q390 40 370 60Q356 78 410 112Q464 78 450 60Q430 40 410 70Z", "#e64980"))

def sahne_svg(n, baslik):
    ust, alt, f = _s(n)
    return (f'<svg viewBox="0 0 540 200" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{n}. cüz: {baslik}" style="width:100%;height:auto;border-radius:16px;display:block">'
            f'<defs><linearGradient id="sk{n}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{ust}"/><stop offset="1" stop-color="{alt}"/></linearGradient></defs>'
            f'<rect width="540" height="200" fill="url(#sk{n})"/>{f()}'
            f'<rect x="12" y="12" width="40" height="28" rx="14" fill="#000" opacity=".45"/><text x="32" y="32" font-size="16" font-weight="800" fill="#fff" text-anchor="middle" font-family="system-ui,sans-serif">{n}</text></svg>')


def _tup(t):
    return t.replace("i", "İ").replace("ı", "I").upper()


def sayfa_html(n, baslik, kapsam, bas, mesaj, konular, ayet, dusun, emo="", ayet_say=0, vahiy="MEKKE"):
    """Çocuk kitabı tarzı resimli cüz sayfası: kâğıt zemin, kurdele başlık, not kâğıtları ve çizim."""
    from html import escape as e
    css = (
        "<style>.ak{background:#fbf2de;border:3px solid #d9c49a;border-radius:18px;padding:12px 12px 16px;font-family:'Trebuchet MS','Segoe UI',system-ui,sans-serif;color:#2a2a2a;position:relative;box-shadow:0 3px 12px rgba(0,0,0,.15);background-image:radial-gradient(rgba(150,120,60,.07) 1px,transparent 1px);background-size:9px 9px}"
        ".ak *{box-sizing:border-box}"
        ".ak-bn{position:relative;margin:0 0 6px}.ak-bn svg{display:block;width:100%;height:auto}"
        ".ak-ay{position:absolute;right:-2px;top:-4px;width:74px;height:74px;display:flex;align-items:center;justify-content:center;text-align:center;font-weight:900;font-size:.72rem;line-height:1.05;background:#fff;border:2.5px dashed #444;border-radius:50% 46% 52% 48%;transform:rotate(8deg)}"
        ".ak-ay b{display:block;font-size:1.15rem}"
        ".ak-sr{background:#b9d7ee;border:3px solid #34566e;padding:9px 22px;margin:0 8px 12px;text-align:center;font-weight:900;font-size:.92rem;line-height:1.25;letter-spacing:.02em;color:#1d3a50;clip-path:polygon(0 0,100% 0,97% 50%,100% 100%,0 100%,3% 50%);transform:rotate(-1deg)}"
        ".ak-bx{position:relative;border:3px solid #2e2e2e;border-radius:6px;padding:20px 14px 12px;margin:20px 6px 12px;font-weight:800;font-size:.9rem;line-height:1.4;text-transform:none;letter-spacing:.01em}"
        ".ak-bx h4{position:absolute;top:-15px;left:50%;transform:translateX(-50%);margin:0;padding:3px 16px;font-size:.9rem;font-weight:900;letter-spacing:.04em;white-space:nowrap;border:3px solid #2e2e2e;border-radius:4px}"
        ".ak-gr{background:#d9e8a4;transform:rotate(-.8deg)}.ak-gr h4{background:#f3b36b}"
        ".ak-gr:before{content:'';position:absolute;top:-24px;left:22px;width:22px;height:30px;background:#e69a3c;border:3px solid #2e2e2e;border-radius:3px}"
        ".ak-gr ul{margin:0;padding:0;list-style:none}.ak-gr li{padding:3px 0 3px 18px;position:relative}.ak-gr li:before{content:'✦';position:absolute;left:0;color:#c0562f}"
        ".ak-ds{background:#fff;border:3px dashed #8a8a8a;border-radius:14px;transform:rotate(.7deg);font-weight:700}.ak-ds h4{background:#ffe3ef;border-style:dashed}"
        ".ak-sp{background:#f4dba5;border-color:#6b5230;transform:rotate(.6deg)}.ak-sp h4{background:#fff;border-color:#6b5230}"
        ".ak-sp:before{content:'';position:absolute;top:-12px;left:16%;width:68%;height:12px;background:radial-gradient(circle at 8px 6px,#fff 4px,#6b5230 5px,transparent 6px) 0 0/22px 12px repeat-x}"
        ".ak-tm{background:#efcf94;border-color:#6b5230;transform:rotate(-.5deg)}.ak-tm h4{background:#f08a5d;color:#fff;border-color:#6b5230;clip-path:polygon(0 0,100% 0,95% 50%,100% 100%,0 100%,5% 50%)}"
        ".ak-tm small{display:block;margin-top:8px;padding-top:8px;border-top:2px dashed #6b5230;font-weight:800}"
        ".ak-im{margin:10px 18px 4px;border:4px solid #fff;border-radius:46% 54% 50% 50%/55% 45% 55% 45%;overflow:hidden;box-shadow:0 3px 10px rgba(0,0,0,.25);transform:rotate(-1.5deg)}.ak-im svg{display:block;width:100%;height:auto}"
        ".ak-em{text-align:center;font-size:1.6rem;letter-spacing:.2rem;margin:2px 0 0}</style>"
    )
    banner = (
        '<div class="ak-bn"><svg viewBox="0 0 420 112" role="img" aria-label="Cüz başlığı"><path d="M6 34H70V88H6L24 61Z" fill="#fff" stroke="#2e2e2e" stroke-width="3" stroke-linejoin="round"/>'
        '<path d="M414 34H350V88H414L396 61Z" fill="#fff" stroke="#2e2e2e" stroke-width="3" stroke-linejoin="round"/>'
        '<path d="M52 18H368V76H52Z" fill="#fff" stroke="#2e2e2e" stroke-width="3" stroke-linejoin="round"/>'
        f'<text x="210" y="60" text-anchor="middle" font-size="40" font-weight="900" fill="#2e2e2e" font-family="Trebuchet MS,system-ui,sans-serif" letter-spacing="2">CÜZ {n}</text>'
        f'<text x="210" y="102" text-anchor="middle" font-size="13" font-weight="800" fill="#555" font-family="Trebuchet MS,system-ui,sans-serif" letter-spacing="1">VAHİY YERİ: {vahiy}</text></svg>'
        f'<div class="ak-ay"><span><b>{ayet_say}</b>AYET</span></div></div>'
    )
    li = "".join(f"<li>{e(_tup(k))}</li>" for k in konular)
    return (
        f'{css}<div class="ak">{banner}'
        f'<div class="ak-sr">{e(_tup(kapsam))}<br>{e(_tup(bas))} İLE BAŞLAR</div>'
        f'<div class="ak-bx ak-ds"><h4>BU BÖLÜMDE</h4>{e(_tup(mesaj))}</div>'
        f'<div class="ak-im">{sahne_svg(n, baslik)}</div><div class="ak-em">{e(emo)}</div>'
        f'<div class="ak-bx ak-gr"><h4>NELER VAR?</h4><ul>{li}</ul></div>'
        f'<div class="ak-bx ak-sp"><h4>ÖNE ÇIKAN AYET</h4>{e(_tup(ayet))}</div>'
        f'<div class="ak-bx ak-tm"><h4>ANA TEMA</h4>{e(_tup(baslik))}<small>🤔 {e(_tup(dusun))}</small></div></div>'
    )
