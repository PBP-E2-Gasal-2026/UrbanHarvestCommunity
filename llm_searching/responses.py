"""Formal Indonesian answer text, composed on the server from database facts.

No model-written text reaches the user: the model only chooses filters and
ranks candidate IDs. Every price, stock figure, and location below comes from
the marketplace rows, so the wording can vary without inventing claims.
"""

import re

MAX_LISTED = 5
TODAY = re.compile(r"hari ini|sekarang|saat ini")

CLARIFY_UNCLEAR = (
    "Mohon maaf, permintaan tersebut belum dapat kami pahami sebagai pencarian "
    "produk. Silakan sebutkan produk, kategori (misalnya sayuran atau buah), "
    "lokasi, atau batas harga yang Anda inginkan."
)
CLARIFY_EMPTY = (
    "Mohon maaf, kami belum menemukan produk yang sesuai. Anda dapat mencoba "
    "kata kunci lain, memperluas lokasi, atau menaikkan batas harga."
)
NOTES = {
    "unsupported": (
        "Sebagian kriteria Anda, misalnya total harga untuk jumlah tertentu atau "
        "jarak, belum dapat kami periksa. Hasil di bawah memakai kriteria lain "
        "yang Anda sebutkan."
    ),
    "unknown_category": (
        "Kategori yang Anda sebutkan belum tersedia di marketplace, sehingga kami "
        "mencari tanpa batasan kategori tersebut."
    ),
    "unknown_category_keyword": (
        "Kategori yang Anda sebutkan belum tersedia di marketplace, sehingga kami "
        "mencarinya berdasarkan nama dan deskripsi produk."
    ),
    "loose_keyword": (
        "Kami belum menemukan produk dengan nama yang persis sama, sehingga kami "
        "menampilkan produk yang memuat kata kunci Anda."
    ),
    "out_of_stock": (
        "Saat ini belum ada produk terkait yang stoknya tersedia, sehingga kami "
        "juga menampilkan produk yang stoknya sedang habis."
    ),
    "degraded": (
        "Peringkat rekomendasi AI sedang tidak tersedia, sehingga produk "
        "ditampilkan berdasarkan hasil filter pencarian."
    ),
}


def rupiah(value):
    return f"Rp{value:,}".replace(",", ".")


def _category_label(filters, cards):
    names = {card.category.get("slug"): card.category.get("name") for card in cards}
    labels = [
        (names.get(slug) or slug.replace("-", " ")).casefold()
        for slug in filters.categories
    ]
    return " dan ".join(dict.fromkeys(labels))


def _opening(prompt, filters, cards, recommend):
    label = _category_label(filters, cards)
    if recommend:
        when = " untuk hari ini" if TODAY.search(prompt.casefold()) else ""
        sentence = (
            f"Berikut rekomendasi {label or 'produk'} yang dapat Anda "
            f"pertimbangkan{when}."
        )
    else:
        count = "satu" if len(cards) == 1 else str(len(cards))
        subject = f"produk {label}" if label else "produk"
        sentence = (
            f"Kami menemukan {count} {subject} yang sesuai dengan pencarian Anda."
        )
    if filters.sort == "price_asc":
        sentence += (
            " Produk kami urutkan dari harga termurah agar Anda mendapatkan harga "
            "terbaik."
            if recommend
            else " Hasilnya diurutkan berdasarkan harga tercantum, dari yang termurah."
        )
    elif filters.sort == "price_desc":
        sentence += (
            " Hasilnya diurutkan berdasarkan harga tercantum, dari yang tertinggi."
        )
    return sentence


def _product_line(index, card, reasons):
    price, unit = rupiah(card.price), card.unit
    place = f" dari {card.location}" if card.location else ""
    if card.stock > 0:
        variants = (
            f"{card.name}{place} dijual {price} per {unit}, dengan stok {card.stock} tersedia.",
            f"{card.name}{place} tersedia dengan harga {price} per {unit} dan stok {card.stock}.",
            f"Selain itu, ada {card.name}{place} seharga {price} per {unit}; stok saat ini {card.stock}.",
        )
        line = variants[index % len(variants)]
    else:
        line = (
            f"{card.name}{place} dijual {price} per {unit}, namun stoknya sedang habis."
        )
    extras = []
    if "within_budget" in reasons:
        extras.append("harganya sesuai batas anggaran Anda")
    if "matches_location" in reasons:
        extras.append("lokasinya sesuai dengan pencarian Anda")
    if extras:
        detail = " dan ".join(extras)
        line += f" {detail[0].upper()}{detail[1:]}."
    return f"- {line}"


def compose(prompt, filters, selected, *, recommend, notes=()):
    """Build the answer for ``selected``, a list of ``(card, reasons)`` pairs."""
    cards = [card for card, _ in selected]
    sections = [_opening(prompt, filters, cards, recommend)]
    if notes:
        sections.append("\n".join(NOTES[note] for note in notes))
    lines = [
        _product_line(index, card, reasons)
        for index, (card, reasons) in enumerate(selected[:MAX_LISTED])
    ]
    if len(selected) > MAX_LISTED:
        lines.append(
            f"Masih ada {len(selected) - MAX_LISTED} produk lain yang dapat Anda "
            "lihat pada daftar di bawah."
        )
    sections.append("\n".join(lines))
    if (
        recommend
        and len(cards) > 1
        and not filters.location
        and filters.min_price is None
        and filters.max_price is None
    ):
        sections.append(
            "Agar rekomendasinya lebih sesuai, Anda dapat menambahkan lokasi atau "
            "batas harga."
        )
    return "\n\n".join(sections)
