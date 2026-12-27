"""What email folders and Gmail labels are called in each language.

One mapping for each language. To add a language, write one more and put it into
`LANGUAGES`; `folder_names` builds its tables from all of them. The names are those of
Gmail, Outlook and Exchange, iCloud, Yahoo, Proton Mail, Yandex and Thunderbird, in
lowercase. A name may stand for only one folder in all languages together.
"""

from __future__ import annotations

from collections.abc import Mapping

__all__ = [
    "FOLDER_ALL_MAIL",
    "FOLDER_ARCHIVES",
    "FOLDER_CALENDAR",
    "FOLDER_DRAFTS",
    "FOLDER_IMPORTANT",
    "FOLDER_INBOX",
    "FOLDER_JUNK",
    "FOLDER_OUTBOX",
    "FOLDER_SENT",
    "FOLDER_STARRED",
    "FOLDER_TRASH",
    "LABEL_CATEGORY",
    "LABEL_STATE",
    "LANGUAGES",
    "OTHER_ITEMS",
    "names_of",
]

FOLDER_INBOX = "Inbox"
FOLDER_SENT = "Sent"
FOLDER_DRAFTS = "Drafts"
FOLDER_TRASH = "Trash"
FOLDER_JUNK = "Junk"
FOLDER_OUTBOX = "Outbox"
FOLDER_ARCHIVES = "Archives"
# Gmail's views, known only inside its `[Gmail]` container and as labels.
FOLDER_ALL_MAIL = "All Mail"
FOLDER_STARRED = "Starred"
FOLDER_IMPORTANT = "Important"
# Folders of an Exchange mailbox that hold no email. Its language is that of `Calendar`.
FOLDER_CALENDAR = "Calendar"
OTHER_ITEMS = "other items"
# Labels of a Takeout that say what state an email is in: opened, unread, archived,
# or a chat. They are no folders.
LABEL_STATE = "state"
# How the labels of Gmail's categories start, such as `Category Social`.
LABEL_CATEGORY = "category"

_Names = Mapping[str, tuple[str, ...]]

_ENGLISH: _Names = {
    FOLDER_INBOX: ("inbox",),
    FOLDER_SENT: ("sent", "sent items", "sent mail", "sent messages", "sent-mail"),
    FOLDER_DRAFTS: ("drafts", "draft"),
    FOLDER_TRASH: ("trash", "deleted items", "deleted messages", "deleted", "bin"),
    FOLDER_JUNK: (
        "junk",
        "junk e-mail",
        "junk email",
        "junk mail",
        "junk-e-mail",
        "spam",
        "bulk",
        "bulk mail",
    ),
    FOLDER_OUTBOX: ("outbox",),
    FOLDER_ARCHIVES: ("archive", "archives"),
    FOLDER_ALL_MAIL: ("all mail",),
    FOLDER_STARRED: ("starred",),
    FOLDER_IMPORTANT: ("important",),
    LABEL_STATE: ("opened", "unread", "archived", "chat", "chats"),
    LABEL_CATEGORY: ("category ",),
    FOLDER_CALENDAR: ("calendar",),
    OTHER_ITEMS: (
        "journal",
        "notes",
        "tasks",
        "contacts",
        "quick contacts",
        "im contacts list",
        "gal contacts",
        "sync issues",
        "recipient cache",
        "conversation action settings",
    ),
}

_SPANISH: _Names = {
    FOLDER_INBOX: ("bandeja de entrada", "recibidos"),
    FOLDER_SENT: (
        "enviados",
        "enviado",
        "elementos enviados",
        "correo enviado",
        "correos enviados",
        "mensajes enviados",
    ),
    FOLDER_DRAFTS: ("borradores", "borrador"),
    FOLDER_TRASH: (
        "papelera",
        "elementos eliminados",
        "mensajes eliminados",
        "correo eliminado",
        "eliminados",
    ),
    FOLDER_JUNK: ("correo no deseado", "correo basura", "no deseado"),
    FOLDER_OUTBOX: ("bandeja de salida",),
    FOLDER_ARCHIVES: ("archivo", "archivos"),
    FOLDER_ALL_MAIL: ("todos", "todos los mensajes"),
    FOLDER_STARRED: ("destacados",),
    FOLDER_IMPORTANT: ("importantes",),
    LABEL_STATE: (
        "abiertos",
        "abierto",
        "no leídos",
        "no leído",
        "archivados",
        "archivado",
    ),
    LABEL_CATEGORY: ("categoría:",),
    FOLDER_CALENDAR: ("calendario",),
    OTHER_ITEMS: (
        "diario",
        "notas",
        "tareas",
        "contactos",
        "contactos rápidos",
        "problemas de sincronización",
        "caché de destinatarios",
    ),
}

_GERMAN: _Names = {
    FOLDER_INBOX: ("posteingang",),
    FOLDER_SENT: (
        "gesendet",
        "gesendete elemente",
        "gesendete objekte",
        "gesendete nachrichten",
    ),
    FOLDER_DRAFTS: ("entwürfe", "entwurf"),
    FOLDER_TRASH: (
        "papierkorb",
        "gelöschte elemente",
        "gelöschte objekte",
        "gelöschte nachrichten",
        "gelöscht",
    ),
    FOLDER_JUNK: ("unerwünschte werbung", "spamverdacht"),
    FOLDER_OUTBOX: ("postausgang",),
    FOLDER_ARCHIVES: ("archiv",),
    FOLDER_ALL_MAIL: ("alle nachrichten",),
    FOLDER_STARRED: ("markiert",),
    FOLDER_IMPORTANT: ("wichtig",),
    LABEL_STATE: ("geöffnet", "ungelesen", "archiviert"),
    LABEL_CATEGORY: ("kategorie ", "kategorie:"),
    FOLDER_CALENDAR: ("kalender",),
    OTHER_ITEMS: (
        "journal",
        "notizen",
        "aufgaben",
        "kontakte",
        "schnellkontakte",
        "synchronisierungsprobleme",
        "empfängercache",
    ),
}

_JAPANESE: _Names = {
    FOLDER_INBOX: ("受信トレイ", "受信箱"),
    FOLDER_SENT: (
        "送信済み",
        "送信済みアイテム",
        "送信済みメール",
        "送信済みトレイ",
        "送信済みメッセージ",
        "送信済",
    ),
    FOLDER_DRAFTS: ("下書き",),
    FOLDER_TRASH: (
        "ゴミ箱",
        "ごみ箱",
        "削除済みアイテム",
        "削除済みメッセージ",
        "削除済み",
    ),
    FOLDER_JUNK: ("迷惑メール",),
    FOLDER_OUTBOX: ("送信トレイ", "送信箱"),
    FOLDER_ARCHIVES: ("アーカイブ",),
    FOLDER_ALL_MAIL: ("すべてのメール",),
    FOLDER_STARRED: ("スター付き",),
    FOLDER_IMPORTANT: ("重要",),
    LABEL_STATE: ("開封済み", "未読", "アーカイブ済み", "チャット"),
    LABEL_CATEGORY: ("カテゴリ:", "カテゴリ：", "カテゴリ "),
    FOLDER_CALENDAR: ("予定表",),
    OTHER_ITEMS: (
        "ジャーナル",
        "メモ",
        "タスク",
        "連絡先",
        "クイック連絡先",
        "同期の問題",
    ),
}

_FRENCH: _Names = {
    FOLDER_INBOX: ("boîte de réception", "courrier entrant"),
    FOLDER_SENT: (
        "envoyés",
        "envoyé",
        "éléments envoyés",
        "messages envoyés",
        "courrier envoyé",
    ),
    FOLDER_DRAFTS: ("brouillons", "brouillon"),
    FOLDER_TRASH: (
        "corbeille",
        "éléments supprimés",
        "messages supprimés",
        "supprimés",
    ),
    FOLDER_JUNK: ("courrier indésirable", "indésirables", "pourriel", "pourriels"),
    FOLDER_OUTBOX: ("boîte d'envoi", "messages en attente"),
    # `Archives` is the name of Thunderbird, in English too.
    FOLDER_ARCHIVES: ("messages archivés",),
    FOLDER_ALL_MAIL: ("tous les messages",),
    FOLDER_STARRED: ("suivis", "favoris"),
    FOLDER_IMPORTANT: ("importants",),
    LABEL_STATE: ("ouverts", "ouvert", "non lus", "non lu", "archivés", "archivé"),
    LABEL_CATEGORY: ("catégorie :", "catégorie:"),
    FOLDER_CALENDAR: ("calendrier",),
    OTHER_ITEMS: (
        "journal",
        "notes",
        "tâches",
        "contacts",
        "contacts rapides",
        "problèmes de synchronisation",
        "cache des destinataires",
    ),
}

_PORTUGUESE: _Names = {
    FOLDER_INBOX: ("caixa de entrada", "entrada"),
    FOLDER_SENT: (
        "enviadas",
        "enviada",
        "itens enviados",
        "e-mails enviados",
        "mensagens enviadas",
        "correio enviado",
    ),
    FOLDER_DRAFTS: ("rascunhos", "rascunho"),
    FOLDER_TRASH: (
        "lixeira",
        "lixo",
        "caixote do lixo",
        "itens excluídos",
        "itens eliminados",
        "mensagens excluídas",
        "excluídos",
    ),
    FOLDER_JUNK: ("lixo eletrônico", "lixo eletrónico", "e-mail de lixo"),
    FOLDER_OUTBOX: ("caixa de saída", "a enviar"),
    FOLDER_ARCHIVES: ("arquivo", "arquivo morto", "arquivamento"),
    FOLDER_ALL_MAIL: (
        "todos os e-mails",
        "todo o correio",
    ),
    FOLDER_STARRED: ("com estrela",),
    FOLDER_IMPORTANT: ("importante",),
    LABEL_STATE: (
        "abertos",
        "aberto",
        "não lidos",
        "não lidas",
        "arquivados",
        "arquivada",
        "arquivado",
    ),
    LABEL_CATEGORY: ("categoria:",),
    FOLDER_CALENDAR: ("calendário",),
    OTHER_ITEMS: (
        "journal",
        "diário",
        "anotações",
        "notas",
        "tarefas",
        "contatos",
        "contactos",
        "contatos rápidos",
        "contactos rápidos",
        "problemas de sincronização",
    ),
}

_RUSSIAN: _Names = {
    FOLDER_INBOX: ("входящие",),
    FOLDER_SENT: (
        "отправленные",
        "отправленные элементы",
        "отправленные письма",
        "отправленные сообщения",
    ),
    FOLDER_DRAFTS: ("черновики",),
    FOLDER_TRASH: (
        "удаленные",
        "удалённые",
        "удаленные элементы",
        "удалённые элементы",
        "корзина",
    ),
    FOLDER_JUNK: ("нежелательная почта", "спам"),
    FOLDER_OUTBOX: ("исходящие",),
    FOLDER_ARCHIVES: ("архив", "архивы"),
    FOLDER_ALL_MAIL: ("вся почта",),
    FOLDER_STARRED: ("помеченные",),
    FOLDER_IMPORTANT: ("важное",),
    LABEL_STATE: (
        "открыто",
        "открытые",
        "непрочитанные",
        "архивированные",
        "в архиве",
        "чат",
    ),
    LABEL_CATEGORY: ("категория ", "категория:"),
    FOLDER_CALENDAR: ("календарь",),
    OTHER_ITEMS: (
        "журнал",
        "дневник",
        "заметки",
        "задачи",
        "контакты",
        "экспресс-контакты",
        "ошибки синхронизации",
    ),
}

_ITALIAN: _Names = {
    FOLDER_INBOX: ("posta in arrivo",),
    FOLDER_SENT: (
        "posta inviata",
        "inviati",
        "inviata",
        "elementi inviati",
        "messaggi inviati",
    ),
    FOLDER_DRAFTS: ("bozze", "bozza"),
    FOLDER_TRASH: (
        "cestino",
        "posta eliminata",
        "elementi eliminati",
        "messaggi eliminati",
        "eliminati",
    ),
    FOLDER_JUNK: ("posta indesiderata", "indesiderata"),
    FOLDER_OUTBOX: ("posta in uscita",),
    FOLDER_ARCHIVES: ("archivio", "archivi"),
    FOLDER_ALL_MAIL: ("tutti i messaggi",),
    FOLDER_STARRED: ("speciali",),
    FOLDER_IMPORTANT: ("importanti",),
    LABEL_STATE: ("aperti", "aperto", "non letti", "da leggere", "archiviati"),
    LABEL_CATEGORY: ("categoria:",),
    FOLDER_CALENDAR: ("calendario",),
    OTHER_ITEMS: (
        "journal",
        "diario",
        "note",
        "attività",
        "contatti",
        "contatti rapidi",
        "problemi di sincronizzazione",
        "cache destinatari",
    ),
}

_DUTCH: _Names = {
    FOLDER_INBOX: ("postvak in",),
    FOLDER_SENT: (
        "verzonden",
        "verzonden items",
        "verzonden berichten",
        "verzonden e-mail",
    ),
    FOLDER_DRAFTS: ("concepten",),
    FOLDER_TRASH: (
        "prullenbak",
        "prullenmand",
        "verwijderde items",
        "verwijderde berichten",
        "verwijderd",
    ),
    FOLDER_JUNK: ("ongewenste e-mail", "ongewenste reclame", "ongewenst"),
    FOLDER_OUTBOX: ("postvak uit",),
    FOLDER_ARCHIVES: ("archief", "archieven"),
    FOLDER_ALL_MAIL: ("alle berichten", "alle e-mail"),
    FOLDER_STARRED: ("met ster",),
    FOLDER_IMPORTANT: ("belangrijk",),
    LABEL_STATE: ("geopend", "ongelezen", "gearchiveerd"),
    LABEL_CATEGORY: ("categorie:",),
    FOLDER_CALENDAR: ("agenda",),
    OTHER_ITEMS: (
        "logboek",
        "notities",
        "taken",
        "contactpersonen",
        "snelle contactpersonen",
        "synchronisatieproblemen",
    ),
}

_POLISH: _Names = {
    FOLDER_INBOX: ("odebrane", "skrzynka odbiorcza"),
    FOLDER_SENT: (
        "wysłane",
        "elementy wysłane",
        "wysłana poczta",
        "wiadomości wysłane",
    ),
    FOLDER_DRAFTS: ("wersje robocze", "kopie robocze", "robocze", "szkice"),
    FOLDER_TRASH: ("kosz", "elementy usunięte", "wiadomości usunięte", "usunięte"),
    FOLDER_JUNK: ("wiadomości-śmieci", "wiadomości śmieci", "niechciane"),
    FOLDER_OUTBOX: ("skrzynka nadawcza", "wychodzące"),
    FOLDER_ARCHIVES: ("archiwum",),
    FOLDER_ALL_MAIL: ("wszystkie",),
    FOLDER_STARRED: ("oznaczone gwiazdką",),
    FOLDER_IMPORTANT: ("ważne",),
    LABEL_STATE: ("otwarte", "otworzone", "nieprzeczytane", "zarchiwizowane", "czat"),
    LABEL_CATEGORY: ("kategoria:",),
    FOLDER_CALENDAR: ("kalendarz",),
    OTHER_ITEMS: (
        "dziennik",
        "notatki",
        "zadania",
        "kontakty",
        "szybkie kontakty",
        "problemy z synchronizacją",
    ),
}

_TURKISH: _Names = {
    FOLDER_INBOX: ("gelen kutusu",),
    FOLDER_SENT: (
        "gönderilmiş öğeler",
        "gönderilen öğeler",
        "gönderilenler",
        "gönderilmiş postalar",
        "gönderilen postalar",
        "gönderilmiş",
    ),
    FOLDER_DRAFTS: ("taslaklar", "taslak"),
    FOLDER_TRASH: (
        "silinmiş öğeler",
        "silinen öğeler",
        "silinenler",
        "silinmiş",
        "çöp kutusu",
        "çöp",
    ),
    FOLDER_JUNK: ("gereksiz e-posta", "gereksiz", "istenmeyen e-posta", "istenmeyen"),
    FOLDER_OUTBOX: ("giden kutusu", "gönderilmemiş"),
    FOLDER_ARCHIVES: ("arşiv", "arşivler"),
    FOLDER_ALL_MAIL: ("tüm postalar",),
    FOLDER_STARRED: ("yıldızlı",),
    FOLDER_IMPORTANT: ("önemli",),
    LABEL_STATE: ("açıldı", "okunmamış", "arşivlenenler", "arşivlendi", "sohbet"),
    LABEL_CATEGORY: ("kategori ", "kategori:"),
    FOLDER_CALENDAR: ("takvim",),
    OTHER_ITEMS: (
        "günlük",
        "notlar",
        "görevler",
        "kişiler",
        "hızlı kişi listesi",
        "eşitleme sorunları",
    ),
}

LANGUAGES: Mapping[str, _Names] = {
    "english": _ENGLISH,
    "spanish": _SPANISH,
    "german": _GERMAN,
    "japanese": _JAPANESE,
    "french": _FRENCH,
    "portuguese": _PORTUGUESE,
    "russian": _RUSSIAN,
    "italian": _ITALIAN,
    "dutch": _DUTCH,
    "polish": _POLISH,
    "turkish": _TURKISH,
}


def names_of(*meanings: str) -> dict[str, str]:
    """Return the names of these folders or labels in all languages.

    Each name is mapped to what it means: `names_of(FOLDER_SENT)` has `gesendet` and
    `envoyés`, both mapped to `Sent`.
    """
    names: dict[str, str] = {}
    for translations in LANGUAGES.values():
        for meaning in meanings:
            for name in translations[meaning]:
                names[name] = meaning
    return names
