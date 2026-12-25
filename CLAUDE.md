# Proje notları

- İki sürüm var: çevrimiçi Streamlit uygulaması (`app.py`) ve çevrimdışı PWA (`docs/`).
- **GÜNCEL KURAL (2026-12-25): Çevrimdışı sürüme (`docs/`) artık yeni bir şey eklenmez; yalnızca çevrimiçi `app.py` geliştirilir.** Aşağıdaki "iki sürüme de" kuralı bu tarihten sonra geçersizdir (çevrimdışı sürümdeki mevcut içerik olduğu gibi kalır; kullanıcı açıkça isterse dokunulur).
- Kullanıcının kalıcı isteği: her değişiklik **iki sürüme de** uygulanır. Çevrimdışı sürümde karşılığı olmayan (internet gerektiren) özellikler hariç: namaz vakitleri, imam sesleri, cüzlerin ses-meal görünümü.
- `docs/data.js` `app.py` verilerinden üretilir. Veri veya soru değişirse yeniden üretilmeli, `docs/sw.js` içindeki `CACHE` sürümü artırılmalı ki telefonlar yeni dosyaları alsın.
- Yanıtlar Türkçe. Değişiklikler `main`'e itilir, Streamlit kendiliğinden güncellenir.
