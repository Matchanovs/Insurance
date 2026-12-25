"""Telegram conversation logic, kept free of the Telegram library so it can be
tested. ``telegram_bot.py`` connects it to a real bot.

Flow (as in the company's earlier Apex Life bot):
  /start -> greeting in three languages, pick a language
  registration: full name (confirm) -> phone (share button or typed) ->
    resident of Uzbekistan? -> PINFL (residents) -> passport -> date of birth
  main menu -> "File an insurance claim" -> insurance type (when TELEGRAM_MENU
  lists two or more checklists) -> policy number
  one message lists every document group; the claimant sends all files at once,
  each is recognised and sorted into its group
  "Review and submit" -> summary (applicant, policy, files per group, what is
  missing) -> "Confirm and submit" -> reference number, status "in review".

Every message goes out in the chat's one language.
"""
from __future__ import annotations

import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime

from .. import statuses as st
from ..products import for_channel
from ..replies import problem_text
from ..service import ClaimsService
from ..store import now as now_iso

log = logging.getLogger(__name__)

BLOCKING = {"empty", "unreadable", "password_protected", "unsupported_type", "too_large"}
LANGS = ["uz", "ru", "en"]
LANG_NAMES = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}
LANG_CHOSEN = {"uz": "O'zbek tili", "ru": "Русский язык", "en": "English"}
AUTO_PHOTO_NAME = re.compile(r"^photo_[A-Za-z0-9_-]+\.jpg$")
# letters (Latin or Cyrillic), with apostrophes, hyphens and dots; at least two words
NAME_RE = re.compile(r"^(?=\S+\s+\S)[^\W\d_](?:[^\W\d_]|['ʻʼ’`\-. ])*$")
PASSPORT_UZ_RE = re.compile(r"^([A-Z]{2})\s?(\d{7})$")
PASSPORT_ANY_RE = re.compile(r"^[A-Z0-9]{5,15}$")
POLICY_RE = re.compile(r"^(?=(?:.*\d){3})[A-Za-z0-9][A-Za-z0-9 /\-]{3,29}$")

UI = {
    # ---- start and registration ----
    "lang_set": {"uz": "Til muvaffaqiyatli tanlandi: {name}", "ru": "Язык успешно выбран: {name}", "en": "Language selected: {name}"},
    "reg_intro": {"uz": "<b>{company}</b> xizmatidan foydalanish uchun qisqa ro'yxatdan o'tishingiz kerak.",
                  "ru": "Чтобы пользоваться сервисом <b>{company}</b>, пройдите короткую регистрацию.",
                  "en": "To use the <b>{company}</b> service, please complete a short registration."},
    "ask_name": {"uz": "Familiya, ism va otangizning ismini (F.I.Sh.) pasportdagidek kiriting.\n\nMasalan: <i>Karimov Aziz Anvarovich</i>",
                 "ru": "Введите фамилию, имя и отчество (Ф.И.О.) как в паспорте.\n\nНапример: <i>Каримов Азиз Анварович</i>",
                 "en": "Enter your full name (surname, first name, patronymic) as in your passport.\n\nExample: <i>Karimov Aziz Anvarovich</i>"},
    "bad_name": {"uz": "F.I.Sh. to'liq kiritilmadi. Kamida familiya va ismni harflar bilan yozing.",
                 "ru": "Ф.И.О. указано не полностью. Укажите хотя бы фамилию и имя буквами.",
                 "en": "The name is incomplete. Please enter at least your surname and first name, in letters."},
    "confirm_name": {"uz": "Kiritilgan F.I.Sh.: <b>{name}</b>\n\nBarchasi to'g'rimi?",
                     "ru": "Указанное Ф.И.О.: <b>{name}</b>\n\nВсё верно?",
                     "en": "Name entered: <b>{name}</b>\n\nIs everything correct?"},
    "btn_correct": {"uz": "Ha, to'g'ri", "ru": "Да, верно", "en": "Yes, correct"},
    "btn_reenter": {"uz": "Qayta kiritish", "ru": "Ввести заново", "en": "Enter again"},
    "ask_phone": {"uz": "Telefon raqamingizni yuboring: pastdagi «Raqamni yuborish» tugmasini bosing yoki raqamni yozing.\n\nMasalan: <i>+998 90 123 45 67</i>",
                  "ru": "Отправьте номер телефона: нажмите кнопку «Отправить номер» внизу или введите номер.\n\nНапример: <i>+998 90 123 45 67</i>",
                  "en": "Send your phone number: press \"Share my number\" below or type the number.\n\nExample: <i>+998 90 123 45 67</i>"},
    "btn_share_phone": {"uz": "Raqamni yuborish", "ru": "Отправить номер", "en": "Share my number"},
    "bad_phone": {"uz": "Telefon raqami noto'g'ri. Iltimos, quyidagi ko'rinishda kiriting: <i>+998 90 123 45 67</i>",
                  "ru": "Неверный номер телефона. Введите его в формате: <i>+998 90 123 45 67</i>",
                  "en": "That phone number is not valid. Please enter it like this: <i>+998 90 123 45 67</i>"},
    "not_own_contact": {"uz": "Iltimos, o'zingizning raqamingizni yuboring.", "ru": "Пожалуйста, отправьте свой собственный номер.",
                        "en": "Please send your own phone number."},
    "phone_saved": {"uz": "Telefon raqami qabul qilindi: <b>{phone}</b>", "ru": "Номер телефона принят: <b>{phone}</b>",
                    "en": "Phone number saved: <b>{phone}</b>"},
    "ask_resident": {"uz": "O'zbekiston Respublikasi rezidentimisiz?", "ru": "Вы являетесь резидентом Республики Узбекистан?",
                     "en": "Are you a resident of the Republic of Uzbekistan?"},
    "ask_pinfl": {"uz": "JShShIR (PINFL) raqamingizni kiriting: 14 ta raqam, pasport yoki ID-kartada ko'rsatilgan.",
                  "ru": "Введите ПИНФЛ: 14 цифр, указан в паспорте или ID-карте.",
                  "en": "Enter your PINFL: the 14-digit personal number shown in your passport or ID card."},
    "bad_pinfl": {"uz": "JShShIR noto'g'ri. U 14 ta raqamdan iborat bo'lishi va tug'ilgan sanangizni o'z ichiga olishi kerak.",
                  "ru": "Неверный ПИНФЛ. Он состоит из 14 цифр и содержит дату рождения.",
                  "en": "That PINFL is not valid. It has 14 digits and includes your date of birth."},
    "ask_passport_uz": {"uz": "Pasport yoki ID-karta seriyasi va raqamini kiriting.\n\nMasalan: <i>AA 1234567</i>",
                        "ru": "Введите серию и номер паспорта или ID-карты.\n\nНапример: <i>AA 1234567</i>",
                        "en": "Enter the series and number of your passport or ID card.\n\nExample: <i>AA 1234567</i>"},
    "ask_passport_any": {"uz": "Pasportingiz seriyasi va raqamini kiriting.", "ru": "Введите серию и номер вашего паспорта.",
                         "en": "Enter your passport number."},
    "bad_passport": {"uz": "Seriya va raqam noto'g'ri. Ikki harf va yetti raqam bo'lishi kerak, masalan: <i>AA 1234567</i>",
                     "ru": "Неверная серия и номер. Нужны две буквы и семь цифр, например: <i>AA 1234567</i>",
                     "en": "The series and number are not valid. Use two letters and seven digits, for example: <i>AA 1234567</i>"},
    "bad_passport_any": {"uz": "Pasport raqami noto'g'ri. Faqat harf va raqamlardan foydalaning.",
                         "ru": "Неверный номер паспорта. Используйте только буквы и цифры.",
                         "en": "That passport number is not valid. Use letters and digits only."},
    "ask_birth": {"uz": "Tug'ilgan sanangizni kiriting (KK.OO.YYYY).\n\nMasalan: <i>25.03.1990</i>",
                  "ru": "Введите дату рождения (ДД.ММ.ГГГГ).\n\nНапример: <i>25.03.1990</i>",
                  "en": "Enter your date of birth (DD.MM.YYYY).\n\nExample: <i>25.03.1990</i>"},
    "bad_birth": {"uz": "Sana noto'g'ri. KK.OO.YYYY ko'rinishida kiriting, masalan: <i>25.03.1990</i>",
                  "ru": "Неверная дата. Введите в формате ДД.ММ.ГГГГ, например: <i>25.03.1990</i>",
                  "en": "That date is not valid. Use DD.MM.YYYY, for example: <i>25.03.1990</i>"},
    "birth_mismatch": {"uz": "Tug'ilgan sana JShShIRdagi sana ({pinfl_date}) bilan mos kelmadi. Iltimos, tekshirib qayta kiriting.",
                       "ru": "Дата рождения не совпадает с датой в ПИНФЛ ({pinfl_date}). Проверьте и введите снова.",
                       "en": "The date of birth doesn't match the one in your PINFL ({pinfl_date}). Please check and enter it again."},
    "registered": {"uz": "Ro'yxatdan o'tish muvaffaqiyatli yakunlandi!\n<b>{company}</b> profili faollashtirildi.",
                   "ru": "Регистрация успешно завершена!\nПрофиль <b>{company}</b> активирован.",
                   "en": "Registration complete!\nYour <b>{company}</b> profile is active."},
    # ---- main menu ----
    "menu": {"uz": "Sizga qanday yordam bera olamiz?", "ru": "Чем мы можем вам помочь?", "en": "How can we help you?"},
    "btn_claim": {"uz": "Sug'urta hodisasi bo'yicha ariza berish", "ru": "Подать заявление по страховому случаю",
                  "en": "File an insurance claim"},
    "btn_status": {"uz": "Arizam holati", "ru": "Статус моего заявления", "en": "My claim status"},
    "btn_profile": {"uz": "Mening profilim", "ru": "Мой профиль", "en": "My profile"},
    "btn_lang": {"uz": "Tilni o'zgartirish", "ru": "Сменить язык", "en": "Change language"},
    "btn_menu": {"uz": "Bosh menyu", "ru": "Главное меню", "en": "Main menu"},
    "btn_edit_profile": {"uz": "Ma'lumotlarni yangilash", "ru": "Обновить данные", "en": "Update my details"},
    "profile": {"uz": "<b>Mening profilim</b>\n\nF.I.Sh.: {name}\nTelefon: {phone}\nRezident: {resident}\nJShShIR: {pinfl}\nPasport: {passport}\nTug'ilgan sana: {birth}",
                "ru": "<b>Мой профиль</b>\n\nФ.И.О.: {name}\nТелефон: {phone}\nРезидент: {resident}\nПИНФЛ: {pinfl}\nПаспорт: {passport}\nДата рождения: {birth}",
                "en": "<b>My profile</b>\n\nName: {name}\nPhone: {phone}\nResident: {resident}\nPINFL: {pinfl}\nPassport: {passport}\nDate of birth: {birth}"},
    "no_claim": {"uz": "Sizda hozircha ariza yo'q.", "ru": "У вас пока нет заявлений.", "en": "You have no claims yet."},
    # ---- claim start ----
    "ask_product": {"uz": "Qaysi sug'urta turi bo'yicha ariza berasiz?", "ru": "По какому виду страхования вы подаёте заявление?",
                    "en": "Which insurance is your claim for?"},
    "product_first": {"uz": "Hujjatlarni yuborishdan oldin sug'urta turini tanlang.",
                      "ru": "Перед отправкой документов выберите вид страхования.",
                      "en": "Please choose the type of insurance before sending documents."},
    "ask_policy": {"uz": "Sug'urta polisining seriyasi va raqamini kiriting.\n\nMasalan: <i>POL-12345678</i>",
                   "ru": "Введите серию и номер страхового полиса.\n\nНапример: <i>POL-12345678</i>",
                   "en": "Enter your insurance policy series and number.\n\nExample: <i>POL-12345678</i>"},
    "bad_policy": {"uz": "Polis raqami noto'g'ri. Iltimos, polisdagidek kiriting, masalan: <i>POL-12345678</i>",
                   "ru": "Неверный номер полиса. Введите его как в полисе, например: <i>POL-12345678</i>",
                   "en": "That policy number is not valid. Please enter it as shown on your policy, for example: <i>POL-12345678</i>"},
    "policy_first": {"uz": "Hujjatlarni yuborishdan oldin polis raqamini kiriting.", "ru": "Перед отправкой документов введите номер полиса.",
                     "en": "Please enter the policy number before sending documents."},
    "welcome": {"uz": "<b>{company}</b>\nHurmatli mijoz, assalomu alaykum!\nSug'urta to'lovi bo'yicha hujjatlaringiz shu yerda qabul qilinadi.\n\nQaysi sug'urta turi bo'yicha murojaat qilyapsiz?",
                "ru": "<b>{company}</b>\nУважаемый клиент, здравствуйте!\nЗдесь принимаются документы для страховой выплаты.\n\nПо какому виду страхования вы обращаетесь?",
                "en": "<b>{company}</b>\nDear customer, welcome.\nThis is where we receive the documents for your insurance claim.\n\nWhich insurance is your claim for?"},
    "continue": {"uz": "Sizda yakunlanmagan murojaat bor: <b>{ref}</b>.\nUni davom ettirishni yoki yangi murojaat ochishni tanlang.",
                 "ru": "У вас есть незавершённое обращение <b>{ref}</b>.\nВыберите: продолжить его или открыть новое.",
                 "en": "You have an unfinished claim, <b>{ref}</b>.\nPlease choose whether to continue it or open a new one."},
    "btn_cancel": {"uz": "Arizani bekor qilish", "ru": "Отменить заявление", "en": "Cancel the claim"},
    "btn_cancel_yes": {"uz": "Ha, bekor qilish", "ru": "Да, отменить", "en": "Yes, cancel it"},
    "btn_cancel_no": {"uz": "Yo'q, davom ettirish", "ru": "Нет, продолжить", "en": "No, continue"},
    "cancel_ask": {"uz": "Arizani bekor qilasizmi? (polis <b>{policy}</b>)\n\nYuklangan hujjatlar o'chiriladi va ariza bizga yuborilmaydi.",
                   "ru": "Отменить заявление? (полис <b>{policy}</b>)\n\nЗагруженные документы будут удалены, заявление не будет отправлено.",
                   "en": "Cancel this claim? (policy <b>{policy}</b>)\n\nThe uploaded documents will be deleted and the claim will not be sent to us."},
    "cancelled": {"uz": "Ariza bekor qilindi. Kerak bo'lsa, istalgan vaqtda yangi ariza ochishingiz mumkin.",
                  "ru": "Заявление отменено. При необходимости вы можете открыть новое в любое время.",
                  "en": "The claim has been cancelled. You can open a new one at any time."},
    "cannot_cancel": {"uz": "Bu ariza allaqachon yuborilgan, uni bekor qilib bo'lmaydi.",
                      "ru": "Это заявление уже отправлено, его нельзя отменить.",
                      "en": "This claim has already been submitted, so it cannot be cancelled."},
    "btn_continue": {"uz": "Davom ettirish", "ru": "Продолжить", "en": "Continue"},
    "btn_new": {"uz": "Yangi murojaat", "ru": "Новое обращение", "en": "New claim"},
    "btn_check": {"uz": "Hujjatlar holati", "ru": "Статус документов", "en": "Document status"},
    "btn_yes": {"uz": "Ha", "ru": "Да", "en": "Yes"},
    "btn_no": {"uz": "Yo'q", "ru": "Нет", "en": "No"},
    "btn_other": {"uz": "Boshqa hujjat", "ru": "Другой документ", "en": "Another document"},
    "started": {"uz": "Arizangiz ro'yxatga olindi.\nAriza raqami: <b>{ref}</b>\nPolis: <b>{policy}</b>\n\n<b>Kerakli hujjatlar:</b>",
                "ru": "Ваше заявление зарегистрировано.\nНомер заявления: <b>{ref}</b>\nПолис: <b>{policy}</b>\n\n<b>Необходимые документы:</b>",
                "en": "Your claim has been registered.\nClaim number: <b>{ref}</b>\nPolicy: <b>{policy}</b>\n\n<b>Documents we need:</b>"},
    "started_tail": {"uz": "Barcha hujjatlarni bir vaqtda rasm yoki PDF (PDF, JPG, PNG) ko'rinishida yuboring. Har birini avtomatik aniqlab, nima yetishmayotganini shu yerda yozamiz.",
                     "ru": "Отправьте все документы сразу, фото или PDF (PDF, JPG, PNG). Мы автоматически распознаем каждый и сообщим здесь, чего не хватает.",
                     "en": "Send all the documents at once as photos or PDF files (PDF, JPG, PNG). We'll recognise each one automatically and tell you here what is missing."},
    "if_needed": {"uz": "kerak bo'lsa", "ru": "при необходимости", "en": "if applicable"},
    "got": {"uz": "{name} qabul qilindi", "ru": "{name}: принято", "en": "{name}: received"},
    "got_but": {"uz": "{name} qabul qilindi, ammo {reason}.", "ru": "{name}: принято, но {reason}.",
                "en": "{name}: received, but {reason}."},
    "dup": {"uz": "Bu fayl avval yuborilgan", "ru": "Этот файл уже был отправлен ранее", "en": "This file was already sent"},
    "bad": {"uz": "{reason}. Iltimos, qaytadan yuboring.", "ru": "{reason}. Пожалуйста, отправьте повторно.",
            "en": "{reason}. Please send it again."},
    "unknown": {"uz": "Hujjat turini aniqlay olmadik", "ru": "Не удалось определить тип документа",
                "en": "We couldn't identify this document"},
    "what_is": {"uz": "Bu qaysi hujjat? Iltimos, ro'yxatdan tanlang:",
                "ru": "Какой это документ? Пожалуйста, выберите из списка:",
                "en": "Which document is this? Please choose from the list:"},
    "what_is_named": {"uz": "«{file}» qaysi hujjat? Iltimos, ro'yxatdan tanlang:",
                      "ru": "Какой документ в файле «{file}»? Пожалуйста, выберите из списка:",
                      "en": "Which document is \"{file}\"? Please choose from the list:"},
    "photo_n": {"uz": "{n}-rasm", "ru": "Фото {n}", "en": "Photo {n}"},
    "left": {"uz": "Yana <b>{n} ta</b> hujjat kerak. Keyingisini yuborishingiz mumkin.",
             "ru": "Осталось документов: <b>{n}</b>. Можете отправить следующий.",
             "en": "<b>{n}</b> more document(s) needed. You can send the next one."},
    "left_none": {"uz": "Barcha majburiy hujjatlar qabul qilindi. Yakunlash uchun «Hujjatlar holati» tugmasini bosing.",
                  "ru": "Все обязательные документы получены. Чтобы завершить, нажмите «Статус документов».",
                  "en": "All required documents are in. To finish, press \"Document status\"."},
    "choose_first": {"uz": "Avval sug'urta turini tanlang:", "ru": "Сначала выберите вид страхования:", "en": "Please choose the insurance type first:"},
    "saved_first": {"uz": "{n} ta fayl qabul qilindi. Ularni tekshirishimiz uchun sug'urta turini tanlang:",
                    "ru": "Файлов получено: {n}. Чтобы мы их проверили, выберите вид страхования:",
                    "en": "{n} file(s) received. So we can check them, please choose the insurance type:"},
    "help": {"uz": "<b>{company}</b> sug'urta to'lovi uchun hujjatlarni qabul qiladi.\n\n"
                   "• Hujjatlarni rasm yoki PDF ko'rinishida shu yerga yuboring.\n"
                   "• «Hujjatlar holati» tugmasi nima qabul qilinganini va nima yetishmayotganini ko'rsatadi.\n\n"
                   "/new — yangi murojaat\n/lang — tilni o'zgartirish",
             "ru": "<b>{company}</b> принимает здесь документы для страховой выплаты.\n\n"
                   "• Отправляйте документы сюда фото или PDF.\n"
                   "• Кнопка «Статус документов» покажет, что получено и чего не хватает.\n\n"
                   "/new — новое обращение\n/lang — сменить язык",
             "en": "<b>{company}</b> receives the documents for your insurance claim here.\n\n"
                   "• Send your documents here as photos or PDF files.\n"
                   "• The \"Document status\" button shows what we have and what is missing.\n\n"
                   "/new — new claim\n/lang — change language"},
    "saved_as": {"uz": "«{name}» sifatida saqlandi.", "ru": "Сохранено как «{name}».", "en": "Saved as \"{name}\"."},
    "noted_other": {"uz": "Fayl «boshqa hujjat» sifatida belgilandi, uni mutaxassisimiz ko'rib chiqadi.",
                    "ru": "Файл отмечен как «другой документ», его рассмотрит наш специалист.",
                    "en": "The file is marked as another document; one of our specialists will review it."},
    "error": {"uz": "Kechirasiz, texnik nosozlik yuz berdi. Iltimos, birozdan so'ng qayta urinib ko'ring yoki /start yuboring.",
              "ru": "Извините, произошёл технический сбой. Пожалуйста, попробуйте чуть позже или отправьте /start.",
              "en": "Sorry, a technical error occurred. Please try again shortly or send /start."},
}


UI.update({
    "docs_intro": {"uz": "Polis raqami qabul qilindi: <b>{policy}</b>\n\n<b>Quyidagi hujjatlarni yuklang:</b>",
                   "ru": "Номер полиса принят: <b>{policy}</b>\n\n<b>Загрузите следующие документы:</b>",
                   "en": "Policy number accepted: <b>{policy}</b>\n\n<b>Please upload the following documents:</b>"},
    "template_caption": {"uz": "<b>Ariza namunasi.</b> Uni to'ldiring, imzolang va boshqa hujjatlar bilan birga yuklang.",
                         "ru": "<b>Образец заявления.</b> Заполните его, подпишите и загрузите вместе с остальными документами.",
                         "en": "<b>Application form.</b> Please fill it in, sign it and upload it with the other documents."},
    "template_below": {"uz": "namunasi quyida", "ru": "образец ниже", "en": "form below"},
    "optional": {"uz": "mavjud bo'lsa", "ru": "при наличии", "en": "if any"},
    "started_tail": {"uz": "Barcha hujjatlarni bir vaqtda rasm yoki PDF ko'rinishida yuboring. Har bir hujjat avtomatik aniqlanadi va tegishli bo'limga joylanadi.\n\nYuklab bo'lgach, «Tekshirish va yuborish» tugmasini bosing.",
                     "ru": "Отправьте все документы сразу, фото или PDF. Каждый документ будет распознан автоматически и отнесён к нужному разделу.\n\nПосле загрузки нажмите «Проверить и отправить».",
                     "en": "Send all the documents at once, as photos or PDF files. Each one is recognised automatically and placed in the right section.\n\nWhen you have finished, press \"Review and submit\"."},
    "btn_review": {"uz": "Tekshirish va yuborish", "ru": "Проверить и отправить", "en": "Review and submit"},
    "btn_submit": {"uz": "Tasdiqlash va yuborish", "ru": "Подтвердить и отправить", "en": "Confirm and submit"},
    "btn_add_more": {"uz": "Yana hujjat qo'shish", "ru": "Добавить документы", "en": "Add more documents"},
    "left": {"uz": "Yana <b>{n} ta</b> majburiy hujjat yetishmayapti.",
             "ru": "Не хватает обязательных документов: <b>{n}</b>.",
             "en": "<b>{n}</b> required document(s) still missing."},
    "left_none": {"uz": "Barcha majburiy hujjatlar yuklandi. Arizani yuborish uchun «Tekshirish va yuborish» tugmasini bosing.",
                  "ru": "Все обязательные документы загружены. Чтобы отправить заявление, нажмите «Проверить и отправить».",
                  "en": "All required documents are uploaded. To submit the claim, press \"Review and submit\"."},
    "staff_note": {"uz": "<b>Xodim izohi:</b> {note}", "ru": "<b>Комментарий сотрудника:</b> {note}",
                   "en": "<b>Note from our staff:</b> {note}"},
    "chat_received": {"uz": "Xabaringiz xodimlarimizga yetkazildi. Tez orada javob beramiz.",
                      "ru": "Ваше сообщение передано нашим сотрудникам. Мы скоро ответим.",
                      "en": "Your message has been passed to our staff. We will reply soon."},
    "review": {"uz": "<b>Arizani yuborishdan oldin ma'lumotlarni tekshiring:</b>\n\nAriza beruvchi: <b>{name}</b>\nPolis raqami: <b>{policy}</b>\n\n<b>Yuklangan hujjatlar:</b>",
               "ru": "<b>Проверьте данные перед отправкой заявления:</b>\n\nЗаявитель: <b>{name}</b>\nНомер полиса: <b>{policy}</b>\n\n<b>Загруженные документы:</b>",
               "en": "<b>Please check the details before submitting:</b>\n\nApplicant: <b>{name}</b>\nPolicy number: <b>{policy}</b>\n\n<b>Uploaded documents:</b>"},
    "review_count": {"uz": "{n} ta fayl", "ru": "файлов: {n}", "en": "{n} file(s)"},
    "review_missing_req": {"uz": "yuklanmagan (majburiy)", "ru": "не загружено (обязательно)", "en": "not uploaded (required)"},
    "review_missing_opt": {"uz": "yuklanmagan", "ru": "не загружено", "en": "not uploaded"},
    "review_unknown": {"uz": "Turi aniqlanmagan fayllar: {n} ta. Ularni mutaxassisimiz ko'rib chiqadi.",
                       "ru": "Файлы без определённого типа: {n}. Их рассмотрит наш специалист.",
                       "en": "Files we couldn't sort: {n}. One of our specialists will review them."},
    "review_problems": {"uz": "Sifati past yoki o'qilmaydigan fayllar: {n} ta. Ularni aniqroq qilib qayta yuborishingizni so'raymiz.",
                        "ru": "Файлы низкого качества или нечитаемые: {n}. Просим отправить их повторно в лучшем качестве.",
                        "en": "Files of low quality or unreadable: {n}. Please send them again more clearly."},
    "review_need": {"uz": "Arizani yuborish uchun majburiy hujjatlarni ham yuklang.",
                    "ru": "Чтобы отправить заявление, загрузите обязательные документы.",
                    "en": "Please upload the required documents to submit the claim."},
    "review_ok": {"uz": "Ma'lumotlar to'g'ri bo'lsa, «Tasdiqlash va yuborish» tugmasini bosing.",
                  "ru": "Если всё верно, нажмите «Подтвердить и отправить».",
                  "en": "If everything is correct, press \"Confirm and submit\"."},
    "add_more": {"uz": "Qo'shimcha hujjatlarni shu yerga yuboring. Tugatgach, «Tekshirish va yuborish» tugmasini bosing.",
                 "ru": "Отправьте дополнительные документы сюда. Затем нажмите «Проверить и отправить».",
                 "en": "Send the additional documents here. Then press \"Review and submit\"."},
    "accepted": {"uz": "<b>Arizangiz muvaffaqiyatli qabul qilindi!</b>\n\nMurojaat raqami: <b>{ref}</b>\nHolati: Ko'rib chiqishga qabul qilindi\n\nMutaxassislarimiz hujjatlarni o'rganib chiqishmoqda. Har qanday o'zgarish bo'yicha sizga xabar beriladi.",
                 "ru": "<b>Ваше заявление успешно принято!</b>\n\nНомер обращения: <b>{ref}</b>\nСтатус: Принято к рассмотрению\n\nНаши специалисты изучают документы. Об изменениях мы сообщим вам.",
                 "en": "<b>Your claim has been received.</b>\n\nReference number: <b>{ref}</b>\nStatus: Accepted for review\n\nOur specialists are reviewing the documents. We will let you know of any change."},
    "status_line": {"uz": "Murojaat raqami: <b>{ref}</b>\nPolis raqami: {policy}\nHolati: <b>{status}</b>",
                    "ru": "Номер обращения: <b>{ref}</b>\nНомер полиса: {policy}\nСтатус: <b>{status}</b>",
                    "en": "Reference number: <b>{ref}</b>\nPolicy number: {policy}\nStatus: <b>{status}</b>"},
    "already_sent": {"uz": "Bu ariza allaqachon yuborilgan.", "ru": "Это заявление уже отправлено.", "en": "This claim has already been submitted."},
    "no_open_claim": {"uz": "Hujjat yuborish uchun avval ariza oching.", "ru": "Чтобы отправить документы, сначала откройте заявление.",
                      "en": "To send documents, please open a claim first."},
    "continue": {"uz": "Sizda yuborilmagan ariza bor (polis <b>{policy}</b>).\nUni davom ettirasizmi yoki yangi ariza ochasizmi?",
                 "ru": "У вас есть неотправленное заявление (полис <b>{policy}</b>).\nПродолжить его или открыть новое?",
                 "en": "You have a claim that hasn't been submitted (policy <b>{policy}</b>).\nWould you like to continue it or open a new one?"},
    "btn_new": {"uz": "Yangi ariza", "ru": "Новое заявление", "en": "New claim"},
    "help": {"uz": "<b>{company}</b> sug'urta hodisasi bo'yicha arizalarni shu yerda qabul qiladi.\n\n"
                   "1. Bosh menyuda «Sug'urta hodisasi bo'yicha ariza berish» tugmasini bosing.\n"
                   "2. Polis raqamini kiriting.\n"
                   "3. Barcha hujjatlarni bir yo'la yuklang.\n"
                   "4. «Tekshirish va yuborish», so'ng «Tasdiqlash va yuborish» tugmasini bosing.\n\n"
                   "/menu — bosh menyu\n/check — arizam holati\n/lang — tilni o'zgartirish",
             "ru": "<b>{company}</b> принимает здесь заявления по страховым случаям.\n\n"
                   "1. В главном меню нажмите «Подать заявление по страховому случаю».\n"
                   "2. Введите номер полиса.\n"
                   "3. Загрузите все документы сразу.\n"
                   "4. Нажмите «Проверить и отправить», затем «Подтвердить и отправить».\n\n"
                   "/menu — главное меню\n/check — статус заявления\n/lang — сменить язык",
             "en": "<b>{company}</b> receives insurance claims here.\n\n"
                   "1. In the main menu, press \"File an insurance claim\".\n"
                   "2. Enter your policy number.\n"
                   "3. Upload all the documents at once.\n"
                   "4. Press \"Review and submit\", then \"Confirm and submit\".\n\n"
                   "/menu — main menu\n/check — claim status\n/lang — change language"},
})


COMMANDS = {
    "uz": [("start", "Boshlash"), ("menu", "Bosh menyu"), ("new", "Yangi ariza"), ("check", "Arizam holati"),
           ("lang", "Tilni o'zgartirish"), ("help", "Yordam")],
    "ru": [("start", "Начать"), ("menu", "Главное меню"), ("new", "Новое заявление"), ("check", "Статус заявления"),
           ("lang", "Сменить язык"), ("help", "Помощь")],
    "en": [("start", "Start"), ("menu", "Main menu"), ("new", "New claim"), ("check", "Claim status"),
           ("lang", "Change language"), ("help", "Help")],
}

REG_STEPS = ("reg_name", "reg_confirm", "reg_phone", "reg_resident", "reg_pinfl", "reg_passport", "reg_birth")


@dataclass
class Out:
    text: str
    buttons: list[list[tuple[str, str]]] = field(default_factory=list)   # rows of (label, callback_data)
    reply_to: int | None = None   # Telegram message id this answers
    keyboard: str | None = None   # "contact:<label>" shows a share-phone button; "remove" hides it
    document: str | None = None   # path of a file to send, with ``text`` as its caption


@dataclass
class Incoming:
    filename: str
    data: bytes
    mime: str | None = None
    message_id: int | None = None


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def esc(s) -> str:
    """Escape text that goes into an HTML-formatted Telegram message."""
    return html.escape(str(s), quote=False)


# ---- validators (pure functions, tested on their own) ------------------------
def clean_name(text: str) -> str | None:
    name = re.sub(r"\s+", " ", (text or "").strip())
    if not (5 <= len(name) <= 100) or not NAME_RE.match(name):
        return None
    return name


def clean_phone(text: str) -> str | None:
    digits = re.sub(r"\D", "", text or "")
    if len(digits) == 9:
        digits = "998" + digits
    if digits.startswith("998"):
        if len(digits) != 12:
            return None
        return f"+998 {digits[3:5]} {digits[5:8]} {digits[8:10]} {digits[10:12]}"
    if 10 <= len(digits) <= 15 and (text or "").strip().startswith("+"):
        return "+" + digits   # a foreign number, typed with its country code
    return None


def pinfl_birth_date(pinfl: str) -> date | None:
    """A PINFL is 14 digits: century/sex, then the birth date as DDMMYY."""
    if not re.fullmatch(r"\d{14}", pinfl or ""):
        return None
    century = {"1": 1800, "2": 1800, "3": 1900, "4": 1900, "5": 2000, "6": 2000}.get(pinfl[0])
    if century is None:
        return None
    try:
        born = date(century + int(pinfl[5:7]), int(pinfl[3:5]), int(pinfl[1:3]))
    except ValueError:
        return None
    return born if born <= date.today() else None


def clean_passport(text: str, resident: bool) -> str | None:
    raw = re.sub(r"\s+", " ", (text or "").strip().upper())
    m = PASSPORT_UZ_RE.match(raw)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    if not resident and PASSPORT_ANY_RE.match(raw.replace(" ", "")):
        return raw.replace(" ", "")
    return None


def clean_birth(text: str) -> date | None:
    raw = re.sub(r"[/\-, ]", ".", (text or "").strip())
    try:
        born = datetime.strptime(raw, "%d.%m.%Y").date()
    except ValueError:
        return None
    today = date.today()
    if born > today or born.year < today.year - 120:
        return None
    return born


def clean_policy(text: str) -> str | None:
    raw = re.sub(r"\s+", " ", (text or "").strip())
    return raw.upper() if POLICY_RE.match(raw) else None


def _mask(value: str | None, keep: int = 4) -> str:
    if not value:
        return "—"
    v = value.replace(" ", "")
    return "•" * max(0, len(v) - keep) + v[-keep:]


class TelegramFlow:
    def __init__(self, service: ClaimsService):
        self.svc = service
        self.store = service.store

    # ---- helpers ------------------------------------------------------------------
    @property
    def langs(self) -> list[str]:
        return LANGS

    @property
    def company(self) -> str:
        return self.svc.settings.company_name

    def lang(self, chat_id: str, hint: str | None = None) -> str:
        """The chat's chosen language, else a guess from the Telegram app's language."""
        chosen = self.store.tg_lang(chat_id)
        if chosen in LANGS:
            return chosen
        hint = (hint or "").lower()[:2]
        return hint if hint in LANGS else LANGS[0]

    def ui(self, key: str, lang: str, **kw) -> str:
        """A UI text with its values escaped (the templates themselves hold the HTML)."""
        kw.setdefault("company", self.company)
        values = {k: esc(v) for k, v in kw.items()}
        custom = getattr(self.svc, "text_overrides", {}).get((key, lang))
        if custom:
            try:
                return custom.format(**values)
            except (KeyError, IndexError, ValueError):
                log.warning("custom bot text %s/%s is broken, using the default", key, lang)
        return UI[key][lang].format(**values)

    def _step(self, chat_id: str) -> tuple[int | None, dict]:
        return self.store.tg_get(chat_id)

    def _set_step(self, chat_id: str, step: str | None, claim_id: int | None = None, **extra) -> None:
        cur_claim, _ = self.store.tg_get(chat_id)
        pending = {"step": step, **extra} if step else {}
        self.store.tg_set(chat_id, claim_id if claim_id is not None else cur_claim, pending)

    def registered(self, chat_id: str) -> bool:
        return bool(self.store.tg_profile(chat_id).get("registered_at"))

    def _check_button(self, lang: str) -> list[list[tuple[str, str]]]:
        return [[(UI["btn_review"][lang], "rv")], [(UI["btn_menu"][lang], "m:menu")]]

    def _menu_button(self, lang: str) -> list[list[tuple[str, str]]]:
        return [[(UI["btn_menu"][lang], "m:menu")]]

    @property
    def product_id(self) -> str:
        """The checklist the bot uses: TELEGRAM_PRODUCT, else the first one offered on Telegram."""
        pid = self.svc.settings.telegram_product
        if pid in self.svc.products:
            return pid
        offered = for_channel(self.svc.products, "telegram") or self.svc.products
        return next(iter(offered))

    @property
    def menu_products(self) -> list[str]:
        """Checklists offered as buttons before the policy number (TELEGRAM_MENU).
        Fewer than two known ones means no menu: the bot uses ``product_id``."""
        ids = []
        for pid in (self.svc.settings.telegram_menu or "").split(","):
            pid = pid.strip()
            if pid in self.svc.products and pid not in ids:
                ids.append(pid)
        return ids if len(ids) >= 2 else []

    def ask_product(self, chat_id: str, lang: str) -> list[Out]:
        self._set_step(chat_id, "product")
        rows = [[(self.svc.products[pid].menu_name(lang), f"pr:{pid}")] for pid in self.menu_products]
        return [Out(self.ui("ask_product", lang), rows + self._menu_button(lang))]

    # ---- start, language ----------------------------------------------------------
    def pick_lang(self) -> list[Out]:
        text = (f"<b>{esc(self.company)}</b>\n\n"
                "Assalomu alaykum! Iltimos, tilni tanlang.\n"
                "Здравствуйте! Пожалуйста, выберите язык.\n"
                "Hello! Please choose a language.")
        return [Out(text, [[(LANG_NAMES[l], f"l:{l}") for l in LANGS]])]

    def start(self, chat_id: str, name: str | None = None, hint: str | None = None) -> list[Out]:
        if self.store.tg_lang(chat_id) not in LANGS:
            return self.pick_lang()
        return self._resume(chat_id, hint)

    def set_lang(self, chat_id: str, name: str | None, code: str) -> list[Out]:
        if code not in LANGS:
            return self.pick_lang()
        self.store.tg_set_lang(chat_id, code)
        return [Out(self.ui("lang_set", code, name=LANG_CHOSEN[code]))] + self._resume(chat_id, code)

    def _resume(self, chat_id: str, hint: str | None = None) -> list[Out]:
        """Carry on from wherever this chat is: registration, policy number or the menu."""
        lang = self.lang(chat_id, hint)
        if not self.registered(chat_id):
            _, pending = self._step(chat_id)
            step = pending.get("step")
            if step in REG_STEPS and step != "reg_name":
                return self._ask(chat_id, step, lang)
            return [Out(self.ui("reg_intro", lang))] + self._ask(chat_id, "reg_name", lang)
        _, pending = self._step(chat_id)
        if pending.get("step") == "policy":
            return self._ask(chat_id, "policy", lang)
        if pending.get("step") == "product" and self.menu_products:
            return self.ask_product(chat_id, lang)
        return self.menu(chat_id, hint)

    def _ask(self, chat_id: str, step: str, lang: str) -> list[Out]:
        prof = self.store.tg_profile(chat_id)
        self._set_step(chat_id, step)
        if step == "reg_name":
            return [Out(self.ui("ask_name", lang))]
        if step == "reg_confirm":
            return [Out(self.ui("confirm_name", lang, name=prof.get("full_name") or ""),
                        [[(UI["btn_correct"][lang], "rc:y"), (UI["btn_reenter"][lang], "rc:n")]])]
        if step == "reg_phone":
            return [Out(self.ui("ask_phone", lang), keyboard="contact:" + UI["btn_share_phone"][lang])]
        if step == "reg_resident":
            return [Out(self.ui("ask_resident", lang), [[(UI["btn_yes"][lang], "res:y"), (UI["btn_no"][lang], "res:n")]])]
        if step == "reg_pinfl":
            return [Out(self.ui("ask_pinfl", lang))]
        if step == "reg_passport":
            return [Out(self.ui("ask_passport_uz" if prof.get("resident") else "ask_passport_any", lang))]
        if step == "reg_birth":
            return [Out(self.ui("ask_birth", lang))]
        if step == "policy":
            return [Out(self.ui("ask_policy", lang))]
        return self.menu(chat_id, lang)

    # ---- registration answers -------------------------------------------------------
    def text(self, chat_id: str, hint: str | None = None, text: str = "") -> list[Out]:
        """Any plain text message: an answer to the current step, else the menu."""
        if self.store.tg_lang(chat_id) not in LANGS:
            return self.pick_lang()
        lang = self.lang(chat_id, hint)
        claim_id, pending = self._step(chat_id)
        step = pending.get("step")
        prof = self.store.tg_profile(chat_id)

        if step == "reg_name":
            name = clean_name(text)
            if not name:
                return [Out(self.ui("bad_name", lang))]
            self.store.tg_profile_set(chat_id, full_name=name)
            return self._ask(chat_id, "reg_confirm", lang)
        if step == "reg_confirm":
            return self._ask(chat_id, "reg_confirm", lang)   # answer with the buttons
        if step == "reg_phone":
            return self.phone(chat_id, hint, text, own=True)
        if step == "reg_resident":
            return self._ask(chat_id, "reg_resident", lang)
        if step == "reg_pinfl":
            pinfl = re.sub(r"\D", "", text or "")
            born = pinfl_birth_date(pinfl)
            if not born:
                return [Out(self.ui("bad_pinfl", lang))]
            self.store.tg_profile_set(chat_id, pinfl=pinfl)
            return self._ask(chat_id, "reg_passport", lang)
        if step == "reg_passport":
            passport = clean_passport(text, bool(prof.get("resident")))
            if not passport:
                return [Out(self.ui("bad_passport" if prof.get("resident") else "bad_passport_any", lang))]
            self.store.tg_profile_set(chat_id, passport=passport)
            return self._ask(chat_id, "reg_birth", lang)
        if step == "reg_birth":
            born = clean_birth(text)
            if not born:
                return [Out(self.ui("bad_birth", lang))]
            from_pinfl = pinfl_birth_date(prof.get("pinfl") or "")
            if from_pinfl and from_pinfl != born:
                return [Out(self.ui("birth_mismatch", lang, pinfl_date=from_pinfl.strftime("%d.%m.%Y")))]
            self.store.tg_profile_set(chat_id, birth_date=born.strftime("%d.%m.%Y"),
                                      registered_at=datetime.now().isoformat(timespec="seconds"))
            self._set_step(chat_id, None)
            return [Out(self.ui("registered", lang))] + self.menu(chat_id, hint)
        if step == "product" and self.menu_products and self.registered(chat_id):
            return self.ask_product(chat_id, lang)
        if step == "policy":
            policy = clean_policy(text)
            if not policy:
                return [Out(self.ui("bad_policy", lang))]
            return self._claim_started(chat_id, claim_id, policy, lang, hint)
        if not self.registered(chat_id):
            return self._resume(chat_id, hint)
        if (text or "").strip():
            # a message to the company: staff read and answer it in the dashboard's chat
            last = self.store.latest_claim_for("telegram", chat_id)
            self.svc.log_incoming(last["id"] if last else None, "telegram", chat_id, "chat", text.strip()[:4000], None)
            return [Out(self.ui("chat_received", lang), self._menu_button(lang))]
        return self.menu(chat_id, hint)

    def phone(self, chat_id: str, hint: str | None, number: str, own: bool) -> list[Out]:
        """A typed number, or a contact shared with the button (own = it is the sender's)."""
        lang = self.lang(chat_id, hint)
        _, pending = self._step(chat_id)
        if pending.get("step") != "reg_phone":
            return self._resume(chat_id, hint)
        if not own:
            return [Out(self.ui("not_own_contact", lang), keyboard="contact:" + UI["btn_share_phone"][lang])]
        phone = clean_phone(number if number.strip().startswith("+") or len(re.sub(r"\D", "", number)) <= 9
                            else "+" + re.sub(r"\D", "", number))
        if not phone:
            return [Out(self.ui("bad_phone", lang), keyboard="contact:" + UI["btn_share_phone"][lang])]
        self.store.tg_profile_set(chat_id, phone=phone)
        return [Out(self.ui("phone_saved", lang, phone=phone), keyboard="remove")] + self._ask(chat_id, "reg_resident", lang)

    def _confirm_name(self, chat_id: str, ok: bool, hint: str | None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        _, pending = self._step(chat_id)
        if pending.get("step") != "reg_confirm":
            return self._resume(chat_id, hint)
        return self._ask(chat_id, "reg_phone" if ok else "reg_name", lang)

    def _resident(self, chat_id: str, yes: bool, hint: str | None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        _, pending = self._step(chat_id)
        if pending.get("step") != "reg_resident":
            return self._resume(chat_id, hint)
        self.store.tg_profile_set(chat_id, resident=1 if yes else 0, **({} if yes else {"pinfl": None}))
        return self._ask(chat_id, "reg_pinfl" if yes else "reg_passport", lang)

    # ---- menu -------------------------------------------------------------------------
    def menu(self, chat_id: str, hint: str | None = None) -> list[Out]:
        if not self.registered(chat_id):
            return self._resume(chat_id, hint)
        lang = self.lang(chat_id, hint)
        _, pending = self._step(chat_id)
        if pending.get("step"):
            self._set_step(chat_id, None)
        return [Out(self.ui("menu", lang), [
            [(UI["btn_claim"][lang], "m:claim")],
            [(UI["btn_status"][lang], "check")],
            [(UI["btn_profile"][lang], "m:profile"), (UI["btn_lang"][lang], "m:lang")],
        ])]

    def profile(self, chat_id: str, hint: str | None = None) -> list[Out]:
        if not self.registered(chat_id):
            return self._resume(chat_id, hint)
        lang = self.lang(chat_id, hint)
        p = self.store.tg_profile(chat_id)
        yes_no = UI["btn_yes"][lang] if p.get("resident") else UI["btn_no"][lang]
        text = self.ui("profile", lang, name=p.get("full_name") or "—", phone=p.get("phone") or "—", resident=yes_no,
                       pinfl=_mask(p.get("pinfl")), passport=_mask(p.get("passport")), birth=p.get("birth_date") or "—")
        return [Out(text, [[(UI["btn_edit_profile"][lang], "m:rereg")], [(UI["btn_menu"][lang], "m:menu")]])]

    def reregister(self, chat_id: str, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        self.store.tg_profile_clear(chat_id)
        return self._ask(chat_id, "reg_name", lang)

    def help(self, chat_id: str = "", hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint) if chat_id else LANGS[0]
        return [Out(self.ui("help", lang), [[(UI["btn_menu"][lang], "m:menu")]])]

    # ---- a new claim: policy number, then all documents at once ---------------------
    def claim_menu(self, chat_id: str, hint: str | None = None) -> list[Out]:
        """"File an insurance claim": continue an unsent claim, or start one."""
        if not self.registered(chat_id):
            return self._resume(chat_id, hint)
        lang = self.lang(chat_id, hint)
        claim = self._current_claim(chat_id)
        if claim is not None and claim["policy_no"]:
            return [Out(self.ui("continue", lang, policy=claim["policy_no"]),
                        [[(UI["btn_continue"][lang], f"cont:{claim['id']}")], [(UI["btn_new"][lang], "new")]]
                        + self._cancel_row(claim, lang))]
        return self.new(chat_id, hint)

    def new(self, chat_id: str, hint: str | None = None) -> list[Out]:
        if self.store.tg_lang(chat_id) not in LANGS:
            return self.pick_lang()
        if not self.registered(chat_id):
            return self._resume(chat_id, hint)
        lang = self.lang(chat_id, hint)
        if self.menu_products:
            return self.ask_product(chat_id, lang)
        return self._open(chat_id, self.product_id, lang)

    def choose_product(self, chat_id: str, pid: str, hint: str | None = None) -> list[Out]:
        """A press on an insurance type in the menu: open a claim with that checklist."""
        if self.store.tg_lang(chat_id) not in LANGS:
            return self.pick_lang()
        if not self.registered(chat_id):
            return self._resume(chat_id, hint)
        lang = self.lang(chat_id, hint)
        if pid not in self.menu_products:
            return self.new(chat_id, hint)
        return self._open(chat_id, pid, lang)

    def _open(self, chat_id: str, pid: str, lang: str) -> list[Out]:
        claim = self._current_claim(chat_id)
        if (claim is None or claim["policy_no"] or self.store.files(claim["id"])
                or claim["product_id"] not in (None, pid)):
            prof = self.store.tg_profile(chat_id)
            claim = self.store.create_claim("telegram", chat_id, prof.get("full_name"), None,
                                            ref_prefix=self.svc.settings.telegram_ref_prefix or "APX")
        if claim["product_id"] != pid:
            self.svc.set_product(claim["id"], pid)
        self.store.tg_set(chat_id, claim["id"], {"step": "policy"})
        return [Out(self.ui("ask_policy", lang))]

    def _claim_started(self, chat_id: str, claim_id: int | None, policy: str, lang: str, hint: str | None) -> list[Out]:
        claim = self.store.claim(claim_id) if claim_id else None
        if not claim or claim["contact"] != chat_id or claim["status"] not in st.FILLABLE:
            return self.new(chat_id, hint)
        if not claim["product_id"]:
            self.svc.set_product(claim["id"], self.product_id)
            claim = self.store.claim(claim["id"])
        self.store.update_claim(claim["id"], policy_no=policy)
        self._set_step(chat_id, None, claim["id"])
        product = self.svc.products[claim["product_id"]]
        template = self.template_path(product)
        lines = [self.ui("docs_intro", lang, policy=policy)]
        for i, d in enumerate(product.documents, 1):
            extra = f" ({UI['optional'][lang]})" if not d.required or d.when else ""
            if template and d.id == "application":
                extra = f" ({UI['template_below'][lang]})"
            lines.append(f"{i}. {esc(d.name(lang))}{extra}")
        lines += ["", self.ui("started_tail", lang)]
        outs = [Out("\n".join(lines), [] if template else self._menu_button(lang))]
        if template:
            outs.append(Out(self.ui("template_caption", lang), self._menu_button(lang), document=str(template)))
        return outs

    def template_path(self, product):
        """The product's application form, if it has one and the file is uploaded."""
        name = getattr(product, "application_template", None)
        if not name:
            return None
        path = self.svc.settings.templates_dir / name
        return path if path.is_file() else None

    def continue_claim(self, chat_id: str, claim_id: int, hint: str | None = None) -> list[Out]:
        claim = self.store.claim(claim_id)
        if not claim or claim["contact"] != chat_id or claim["status"] not in st.FILLABLE:
            return self.claim_menu(chat_id, hint)
        self.store.tg_set(chat_id, claim["id"])
        return self.review(chat_id, hint)

    def _current_claim(self, chat_id: str):
        """The claim this chat is filling in (not yet submitted), if any."""
        claim_id, _ = self.store.tg_get(chat_id)
        claim = self.store.claim(claim_id) if claim_id else None
        if claim is None or claim["contact"] != chat_id or claim["status"] not in st.FILLABLE:
            claim = self.store.open_claim_for("telegram", chat_id)
        return claim

    # ---- files ----------------------------------------------------------------------
    def files(self, chat_id: str, name: str | None, items: list[Incoming], hint: str | None = None) -> list[Out]:
        """Documents: accepted once registered and the claim has a policy number."""
        if self.store.tg_lang(chat_id) not in LANGS:
            return self.pick_lang()
        lang = self.lang(chat_id, hint)
        first = items[0].message_id if items else None
        if not self.registered(chat_id):
            outs = self._resume(chat_id, hint)
            outs[0].reply_to = first
            return outs
        _, pending = self._step(chat_id)
        if pending.get("step") == "policy":
            return [Out(self.ui("policy_first", lang), reply_to=first)] + self._ask(chat_id, "policy", lang)
        if pending.get("step") == "product" and self.menu_products:
            return [Out(self.ui("product_first", lang), reply_to=first)] + self.ask_product(chat_id, lang)
        claim = self._current_claim(chat_id)
        if claim is None or not claim["policy_no"]:
            return [Out(self.ui("no_open_claim", lang), [[(UI["btn_claim"][lang], "m:claim")]], first)]
        if not claim["product_id"]:
            self.svc.set_product(claim["id"], self.product_id)
            claim = self.store.claim(claim["id"])
        return self._ingest(chat_id, claim, items, lang)

    def file(self, chat_id: str, name: str | None, filename: str, data: bytes, mime: str | None,
             hint: str | None = None, message_id: int | None = None) -> list[Out]:
        return self.files(chat_id, name, [Incoming(filename, data, mime, message_id)], hint)

    def _ingest(self, chat_id: str, claim, items: list[Incoming], lang: str) -> list[Out]:
        """One answer for the batch, plus a question for each file that wasn't recognised."""
        self.store.tg_set(chat_id, claim["id"])
        if len(items) == 1:
            results = [self.svc.ingest_file(claim, items[0].filename, items[0].data, items[0].mime)]
        else:   # recognise the files of an album side by side
            with ThreadPoolExecutor(max_workers=min(4, len(items))) as pool:
                results = list(pool.map(lambda it: self.svc.ingest_file(claim, it.filename, it.data, it.mime), items))
        first = items[0].message_id
        product = self.svc.product(claim)

        single = len(items) == 1
        lines: list[str] = []
        questions: list[Out] = []
        n_photo = 0
        for it, res in zip(items, results):
            if AUTO_PHOTO_NAME.match(it.filename):
                n_photo += 1
                label = self.ui("photo_n", lang, n=n_photo)
            else:
                label = esc(it.filename)
            reason = ", ".join(problem_text(p, lang) for p in res.problems)
            names = ", ".join(product.document(d).name(lang) for d in res.doc_types if product.document(d))
            blocked = bool(set(res.problems) & BLOCKING)
            if res.duplicate:
                line = self.ui("dup", lang)
            elif blocked:
                line = self.ui("bad", lang, reason=_cap(reason))
            elif names and reason:
                line = self.ui("got_but", lang, name=names, reason=reason)
            elif names:
                line = self.ui("got", lang, name=names)
            elif reason:
                line = self.ui("bad", lang, reason=_cap(reason))
            else:
                line = self.ui("unknown", lang)
            if not res.duplicate and not names and not blocked:
                questions.append(self._type_question(product, res, it, lang, named=not single and it.message_id is None))
                if single and not reason:
                    return questions   # the question says it all
            lines.append(line if single else f"<b>{label}</b>: {line}")

        lines += ["", self._progress(claim["id"], lang)]
        return [Out("\n".join(lines), self._check_button(lang), first)] + questions

    def _type_question(self, product, res, it: Incoming, lang: str, named: bool) -> Out:
        rows = [[(d.name(lang), f"t:{res.file_id}:{d.id}")] for d in product.documents]
        rows.append([(UI["btn_other"][lang], f"t:{res.file_id}:-")])
        text = self.ui("what_is_named", lang, file=res.filename) if named else self.ui("what_is", lang)
        return Out(text, rows, it.message_id)

    def _progress(self, claim_id: int, lang: str) -> str:
        result = self.svc.check(claim_id)
        n = len(result.missing) if result else 0
        return self.ui("left", lang, n=n) if n else self.ui("left_none", lang)

    def tag_file(self, chat_id: str, file_id: int, doc_id: str, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        f = self.store.file(file_id)
        claim = self.store.claim(f["claim_id"]) if f else None
        if not claim or claim["contact"] != chat_id:
            return []
        if claim["status"] not in st.FILLABLE:
            return [Out(self.ui("already_sent", lang), self._menu_button(lang))]
        product = self.svc.product(claim)
        if doc_id == "-" or product is None or product.document(doc_id) is None:
            self.svc.set_file_types(file_id, [], by_staff=False)
            return [Out(self.ui("noted_other", lang), self._check_button(lang))]
        # claimant's own choice: not marked as staff-verified
        self.svc.set_file_types(file_id, [doc_id], by_staff=False)
        text = self.ui("saved_as", lang, name=product.document(doc_id).name(lang)) + "\n\n" + self._progress(claim["id"], lang)
        return [Out(text, self._check_button(lang))]

    # ---- review and submit ------------------------------------------------------------
    def review(self, chat_id: str, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        if not self.registered(chat_id):
            return self._resume(chat_id, hint)
        claim = self._current_claim(chat_id)
        if claim is None or not claim["policy_no"]:
            return self.status(chat_id, hint)
        product = self.svc.product(claim)
        result = self.svc.check(claim["id"])
        counts: dict[str, int] = {}
        for f in self.store.files(claim["id"]):
            if f["duplicate_of"] or set(_json_list(f["problems"])) & BLOCKING:
                continue
            for d in _json_list(f["doc_types"]):
                counts[d] = counts.get(d, 0) + 1
        prof = self.store.tg_profile(chat_id)
        lines = [self.ui("review", lang, name=prof.get("full_name") or claim["contact_name"] or "—", policy=claim["policy_no"])]
        for i, d in enumerate(product.documents, 1):
            n = counts.get(d.id, 0)
            if n:
                state = self.ui("review_count", lang, n=n)
            else:
                required = d.required and not d.when
                state = self.ui("review_missing_req" if required else "review_missing_opt", lang)
            lines.append(f"{i}. {esc(d.name(lang))}: {state}")
        notes = []
        if result.unrecognised:
            notes.append(self.ui("review_unknown", lang, n=len(result.unrecognised)))
        if result.problem_files:
            notes.append(self.ui("review_problems", lang, n=len(result.problem_files)))
        if result.missing:
            notes.append(self.ui("review_need", lang))
            buttons = [[(UI["btn_add_more"][lang], "add")], [(UI["btn_menu"][lang], "m:menu")]] + self._cancel_row(claim, lang)
        else:
            notes.append(self.ui("review_ok", lang))
            buttons = [[(UI["btn_submit"][lang], f"sub:{claim['id']}")], [(UI["btn_add_more"][lang], "add")]] \
                + self._cancel_row(claim, lang)
        if claim["status"] == "needs_docs" and claim["staff_note"]:
            notes.insert(0, self.ui("staff_note", lang, note=claim["staff_note"]))
        lines += [""] + notes
        return [Out("\n".join(lines), buttons)]

    def add_more(self, chat_id: str, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        claim = self._current_claim(chat_id)
        if claim is None or not claim["policy_no"]:
            return self.claim_menu(chat_id, hint)
        return [Out(self.ui("add_more", lang), self._check_button(lang))]

    def submit(self, chat_id: str, claim_id: int, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        claim = self.store.claim(claim_id)
        if not claim or claim["contact"] != chat_id:
            return self.menu(chat_id, hint)
        if claim["status"] not in st.FILLABLE:
            return [Out(self.ui("already_sent", lang) + "\n\n" + self._status_text(claim, lang), self._menu_button(lang))]
        result = self.svc.check(claim["id"])
        if result is None or result.missing:
            self.store.tg_set(chat_id, claim["id"])
            return self.review(chat_id, hint)
        self.store.update_claim(claim["id"], status="in_review", submitted_at=claim["submitted_at"] or now_iso())
        self._set_step(chat_id, None, claim["id"])
        text = self.ui("accepted", lang, ref=claim["ref"])
        self.svc.log_outgoing(claim["id"], "telegram", chat_id, None, _plain(text), "sent")
        for cb in getattr(self.svc, "on_submit", []):
            try:
                cb(self.store.claim(claim["id"]))
            except Exception:  # pragma: no cover
                pass
        return [Out(text, self._menu_button(lang))]

    # ---- cancelling a claim that was never submitted -------------------------------
    def _cancel_row(self, claim, lang: str) -> list:
        return [[(UI["btn_cancel"][lang], f"cx:{claim['id']}")]] if claim["status"] in st.UNSENT else []

    def ask_cancel(self, chat_id: str, claim_id: int, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        claim = self.store.claim(claim_id)
        if not claim or claim["contact"] != chat_id:
            return self.menu(chat_id, hint)
        if claim["status"] not in st.UNSENT:
            return [Out(self.ui("cannot_cancel", lang) + "\n\n" + self._status_text(claim, lang), self._menu_button(lang))]
        return [Out(self.ui("cancel_ask", lang, policy=claim["policy_no"] or "—"),
                    [[(UI["btn_cancel_yes"][lang], f"cxy:{claim['id']}")], [(UI["btn_cancel_no"][lang], "rv")]])]

    def cancel(self, chat_id: str, claim_id: int, hint: str | None = None) -> list[Out]:
        lang = self.lang(chat_id, hint)
        claim = self.store.claim(claim_id)
        if not claim or claim["contact"] != chat_id:
            return self.menu(chat_id, hint)
        if claim["status"] not in st.UNSENT:
            return [Out(self.ui("cannot_cancel", lang) + "\n\n" + self._status_text(claim, lang), self._menu_button(lang))]
        self.store.delete_claim_files(claim["id"])
        self.store.update_claim(claim["id"], status="cancelled")
        current, _ = self.store.tg_get(chat_id)
        if current == claim["id"]:
            self.store.tg_set(chat_id, None)
        return [Out(self.ui("cancelled", lang), [[(UI["btn_claim"][lang], "m:claim")], [(UI["btn_menu"][lang], "m:menu")]])]

    def _status_text(self, claim, lang: str) -> str:
        return self.ui("status_line", lang, ref=claim["ref"], policy=claim["policy_no"] or "—",
                       status=st.client_label(claim["status"], lang))

    def status(self, chat_id: str, hint: str | None = None) -> list[Out]:
        """"My claim status": the unsent claim's review, else the last claim's status."""
        if self.store.tg_lang(chat_id) not in LANGS:
            return self.pick_lang()
        if not self.registered(chat_id):
            return self._resume(chat_id, hint)
        lang = self.lang(chat_id, hint)
        claim = self._current_claim(chat_id)
        if claim is not None and claim["policy_no"]:
            return self.review(chat_id, hint)
        last = self.store.q("SELECT * FROM claims WHERE channel='telegram' AND contact=? AND policy_no IS NOT NULL "
                            "ORDER BY id DESC LIMIT 1", chat_id)
        if not last:
            return [Out(self.ui("no_claim", lang), [[(UI["btn_claim"][lang], "m:claim")], [(UI["btn_menu"][lang], "m:menu")]])]
        return [Out(self._status_text(last[0], lang), self._menu_button(lang))]

    check = status

    def answer(self, chat_id: str, qid: str, yes: bool, hint: str | None = None) -> list[Out]:
        claim = self._current_claim(chat_id)
        if claim is None:
            return self.claim_menu(chat_id, hint)
        self.svc.set_answer(claim["id"], qid, yes)
        return self.review(chat_id, hint)

    # ---- buttons ----------------------------------------------------------------------
    def callback(self, chat_id: str, name: str | None, data: str, hint: str | None = None) -> list[Out]:
        simple = {"check": self.status, "rv": self.review, "add": self.add_more, "new": self.new}
        if data in simple:
            return simple[data](chat_id, hint)
        kind, _, rest = data.partition(":")
        try:
            if kind == "l":
                return self.set_lang(chat_id, name, rest)
            if kind == "rc":
                return self._confirm_name(chat_id, rest == "y", hint)
            if kind == "res":
                return self._resident(chat_id, rest == "y", hint)
            if kind == "m":
                if rest == "lang":
                    return self.pick_lang()
                return {"menu": self.menu, "claim": self.claim_menu, "profile": self.profile,
                        "rereg": self.reregister}.get(rest, self.menu)(chat_id, hint)
            if kind == "pr":
                return self.choose_product(chat_id, rest, hint)
            if kind == "cont":
                return self.continue_claim(chat_id, int(rest), hint)
            if kind == "sub":
                return self.submit(chat_id, int(rest), hint)
            if kind == "cx":
                return self.ask_cancel(chat_id, int(rest), hint)
            if kind == "cxy":
                return self.cancel(chat_id, int(rest), hint)
            if kind == "t":
                fid, _, doc = rest.partition(":")
                return self.tag_file(chat_id, int(fid), doc, hint)
            if kind == "q":
                qid, _, yn = rest.rpartition(":")
                return self.answer(chat_id, qid, yn == "y", hint)
        except ValueError:
            pass
        return self.menu(chat_id, hint) if self.registered(chat_id) else self.start(chat_id, name, hint)


def _json_list(raw) -> list:
    import json
    try:
        v = json.loads(raw or "[]")
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def _plain(text: str) -> str:
    return html.unescape(re.sub(r"</?[bi]>", "", text))
