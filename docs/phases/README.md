# Bosqichlar: nima qurildi va qanday tekshiriladi

Hammasi bitta dastur, shuning uchun tekshirishni bir marta ishga tushirib, ketma-ket bajarish mumkin.

```bash
docker compose up --build --wait
```

```bash
docker compose exec web python manage.py seed_demo
```

Buyruq loginlar va parolni chiqaradi. Har bir xodimni alohida brauzer oynasida (yoki inkognito) oching.

## 0. Asos
Kirish, rollar bo'yicha menyu, kompaniyalar bir-birining ma'lumotini ko'rmasligi, audit jurnali, shifrlash.
1. `demo.admin` bilan kiring → **Audit jurnali**: kirishingiz yozilgan.
2. `demo.kuzatuvchi` bilan kiring: Da'volar va Sozlamalar menyuda yo'q.

## 1. Polislar
Excel/CSV import (ustunlarni moslash, xatolar qator raqami bilan), qidiruv.
1. `demo.mutaxassis` → **Polislar**: `KR-884512` ni qidiring.
2. **Import** → o'z faylingiz (100 ga yaqin polis) → ustunlarni tekshiring → natija va xatolar ro'yxatini ko'ring.

## 2. Da'volar
Holatlar, muddatlar (SLA), izohlar, tarix. Holat faqat ruxsat etilgan tartibda o'zgaradi.
1. Polis sahifasida **Da'vo ochish** → da'voga izoh yozing → **Tarix** da ko'rinadi.

## 3. Hujjatlar va matnni o'qish (OCR)
Rasm va PDF yuklash, o'zbek/rus matnini o'qish, bank xatidan summalarni ajratish, hujjatlar ro'yxati.
1. Haqiqiy bank xati rasmini «Bank ma'lumotnomasi» turi bilan yuklang.
2. **Ma'lumotlar** bo'limida taklif qilingan summalarni xat bilan solishtiring, xatosini tuzating.
3. Hamma majburiy hujjat qabul qilingach, holat o'zi «Ko'rib chiqilmoqda» bo'ladi.

## 4. Bank xatlari (email)
Pochta qutisi faqat o'qiladi: hech narsa o'chirilmaydi yoki o'zgartirilmaydi.
1. `demo.mutaxassis` → **Kiruvchi xatlar**: sinov xati polisga moslangan → **Da'vo ochish**.
2. Haqiqiy quti: `demo.admin` → Sozlamalar → Pochta qutilari (Gmail uchun «ilova paroli») → **Ulanishni tekshirish**. Telefondan PDF
   yuboring: 2–3 daqiqada ko'rinadi.

## 5. Telegram bot
1. Telegram'da @BotFather → `/newbot` → tokenni Sozlamalar → Telegram bot ga kiriting.
2. Da'vo sahifasida arizachining telefonini kiriting → **Telegram havolasini yaratish** → havolani telefonda oching.
3. Raqamni tasdiqlang, pasport rasmini yuboring: da'voda o'z qatorida paydo bo'ladi.

## 6. Ma'lumotlar va tekshiruvlar
Har maydonning manbasi va «Tasdiqlandi» belgisi; to'xtatuvchi xatoda qo'mitaga yuborilmaydi.
1. Qarzda jami summani 1 so'mga o'zgartiring → **Tekshiruvlar** da aniq farq chiqadi.

## 7. Bayonnoma
Word shablondan bayonnoma, summalar so'z bilan, brauzerda ko'rish, Wordda tuzatilganini yuklash.
1. **Bayonnoma** → **Bayonnoma loyihasi** → faylni Wordda oching. Sozlamalarda (Mahsulotlar, Kompaniya, Qo'mita) bo'sh
   qolgan qiymat bo'lsa, loyiha tayyorlanmaydi va qaysi biri ekani yoziladi.
2. **Sizdan kerak:** haqiqiy shablon va 6 ta bayonnoma. Hozirgi matn SPEC asosida yozilgan namuna, uni rasmiy hujjatda
   ishlatmang. Solishtirish usuli README.md da (`check_protocol`).

## 8. Qo'mita
Ovoz berish, qaytarish, rad etish (faqat rais), raqam va o'zgarmas yakuniy bayonnoma.
1. `demo.kotib` → **Qo'mita navbati** → da'voni izoh bilan qaytaring.
2. `demo.mutaxassis` tuzatib qayta yuboradi → `demo.kotib` va `demo.rais` tasdiqlaydi → raqam beriladi.

## 9. To'lov, yopish, hisobot
1. `demo.moliya` → **To'lovlar** → to'lovni kiriting → **Yopish**.
2. **Hisobotlar** → davrni tanlab Excel faylni yuklang.

## 10. AI yordamchi (MCP)
AI faqat ruxsat berilgan narsani ko'radi. Ovoz berish, to'lov, rollar va o'chirish unga yopiq.
1. `demo.admin` → Sozlamalar → **API tokenlar** → yarating; sahifadagi tayyor sozlamani Claude Desktop'ga qo'ying.
2. «Qaysi da'volarda hujjat yetishmayapti?» deb so'rang. Eslatma taklifi **AI takliflari** da tasdiqlanadi.

## 11. Sozlamalarni AI orqali o'zgartirish
1. AI'ga «nogironlik uchun TMEK xulosasini majburiy qil» deng → Sozlamalar → **O'zgarishlar tarixi** da farqni ko'ring,
   tasdiqlang. **Qaytarish** eski holatni tiklaydi.

## 12. Server
O'rnatish, zaxira nusxa, tiklash: [../DEPLOY.md](../DEPLOY.md).

## Ochiq savollar (hozir standart javob ishlaydi, hammasi sozlanadi)

| | Savol | Hozir |
| --- | --- | --- |
| OPEN-1 | Qarz sug'urta pulidan ko'p bo'lsa? | kichigi to'lanadi, ogohlantirish chiqadi |
| OPEN-2 | Bank jami summasi asosiy qarz + foizga teng bo'lmasa? | bank jami summasi, farq ko'rsatiladi |
| OPEN-3 | Istisnolar (5.1-band) ro'yxati | mutaxassis qo'lda belgilaydi; kutish davri qoidasi o'chiq |
| OPEN-4 | Rad etish bayonnomasi shakli | oddiy qaror hujjati |
| OPEN-5 | Sug'urta hodisasi dalolatnomasi | tayyorlanmaydi |
| OPEN-6 | Nogironlik bayonnomasi shakli | o'lim bayonnomasi tuzilishi asosida |
| OPEN-7 | E-IMZO | yo'q; bayonnoma qog'ozda imzolanadi |
