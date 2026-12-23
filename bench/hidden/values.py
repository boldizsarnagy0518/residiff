"""Made-up but realistic base data: numbers, times, text, codes and column names.

Nothing here knows about the planted errors. Every function takes a numpy random
generator, so the same seed gives the same data.
"""

import unicodedata

import numpy as np

# ---------------------------------------------------------------- numbers


def numbers(rng, n, decimals, size, shape=None):
    """Floats whose typical magnitude is `size`. decimals=None keeps full precision."""
    shape = shape or str(rng.choice(["skewed", "bell", "flat", "signed", "refunds", "price list"]))
    if shape == "bell":
        x = rng.normal(size, size * rng.uniform(0.05, 0.35), n)
    elif shape == "flat":
        x = rng.uniform(0.1 * size, 2 * size, n)
    elif shape == "signed":
        x = rng.normal(0, 1.4 * size, n)
    else:
        x = size * rng.lognormal(0, rng.uniform(0.3, 1.1), n)
        if shape == "refunds":
            x = np.where(rng.random(n) < rng.uniform(0.03, 0.3), -x, x)
        if shape == "price list":
            x = rng.choice(x[: int(rng.integers(80, 400))], n)
    return x if decimals is None else np.round(x, decimals) + 0.0


def random_size(rng, smallest, decimals=None):
    """A magnitude from `smallest` up to a few hundred times that.

    It stays small enough that a value has at most 15 significant digits.
    """
    largest = 1e13 / 10 ** (decimals or 0)
    return float(min(smallest * 10 ** rng.uniform(0, 2.5), max(largest, smallest)))


# ---------------------------------------------------------------- times

DAY = 86_400


def times(rng, n, resolution="s"):
    """Timestamps over 430 to 1700 days, as datetime64[us]."""
    start = np.datetime64("2010-01-01") + rng.integers(0, 4300)
    days = int(rng.integers(430, 1700))
    pattern = rng.choice(["flat", "growing", "steady"])
    if pattern == "steady":
        position = rng.permutation((np.arange(n) + rng.random(n)) / n)
    else:
        position = rng.random(n) ** (0.65 if pattern == "growing" else 1.0)
    dates = start + np.floor(position * days).astype(int)

    clock = rng.choice(["all day", "office", "evening"])
    if clock == "office":
        dates = np.busday_offset(dates, 0, roll="forward")
        seconds = rng.normal(12.5 * 3600, 2.2 * 3600, n)
    elif clock == "evening":
        seconds = rng.normal(18 * 3600, 3.5 * 3600, n)
    else:
        seconds = rng.uniform(0, DAY, n)
    seconds = np.floor(seconds).astype(np.int64) % DAY

    result = dates.astype("datetime64[us]") + seconds.astype("timedelta64[s]")
    if resolution == "min":
        result = result.astype("datetime64[m]").astype("datetime64[us]")
    elif resolution == "ms":
        result = result + rng.integers(0, 1000, n).astype("timedelta64[ms]")
    elif resolution == "us":
        result = result + rng.integers(0, 1_000_000, n).astype("timedelta64[us]")
    return result


def dates(rng, n):
    return times(rng, n).astype("datetime64[D]")


# ---------------------------------------------------------------- text


def _split(text):
    return [part.strip() for part in text.split(",")]


# Word lists per language. `street` is a pattern, `suffix` holds company forms.
LANGUAGES = {
    "en": dict(
        first="James, Mary, Robert, Patricia, John, Jennifer, Michael, Linda, David, Susan, William, Karen, Thomas, Nancy, Daniel, Emily, Andrew, Grace, Kevin, Laura",
        last="Smith, Johnson, Williams, Brown, Jones, Miller, Davis, Wilson, Anderson, Taylor, Moore, Jackson, Martin, Thompson, White, Harris, Clark, Lewis, Walker, Hall, McDonald, O'Brien",
        city="London, Manchester, Leeds, Bristol, Chicago, Boston, Seattle, Denver, Austin, Portland, Toronto, Dublin, Glasgow, Cardiff, New York, Los Angeles, San Diego, Kansas City, Sydney, Perth, Auckland, Wellington, Newcastle upon Tyne, Milton Keynes",
        street="{n} {w} Street", road="High, Church, Station, Victoria, Park, Mill, King, Queen, Green, Maple, Oak, Washington",
        suffix="Ltd, Inc., LLC, Group, & Sons, Holdings",
        words="delivery, was, late, customer, asked, for, refund, box, damaged, called, back, on, Monday, left, with, neighbour, invoice, sent, again, wrong, size, returned, to, warehouse, address, updated, paid, by, card, waiting, reply, gift, wrap, requested",
    ),
    "hu": dict(
        first="Ádám, Ágnes, András, Árpád, Balázs, Béla, Dániel, Dóra, Erzsébet, Eszter, Gábor, Gergő, György, Ildikó, István, János, Jolán, József, Katalin, László, Mária, Márton, Péter, Réka, Sándor, Virág, Zoltán, Zsófia, Ödön, Örs",
        last="Szabó, Kovács, Tóth, Varga, Horváth, Kiss, Molnár, Németh, Farkas, Balogh, Papp, Takács, Juhász, Lakatos, Mészáros, Oláh, Rácz, Fekete, Szilágyi, Török, Fehér, Gál, Kőműves, Győri, Bíró, Hegedűs, Pálfi",
        city="Győr, Pécs, Debrecen, Székesfehérvár, Nyíregyháza, Kecskemét, Szombathely, Szolnok, Tatabánya, Kaposvár, Békéscsaba, Érd, Veszprém, Zalaegerszeg, Sopron, Dunaújváros, Hódmezővásárhely, Gyöngyös, Őrbottyán, Sárvár, Kőszeg, Keszthely",
        street="{w} utca {n}.", road="Kossuth Lajos, Petőfi Sándor, Rákóczi, Széchenyi, Arany János, Ady Endre, Béke, Szőlő, Virág, Fő, Bartók Béla, Jókai",
        suffix="Kft., Zrt., Bt., Nyrt.",
        words="szállítás, késett, csomag, sérült, visszaküldött, számla, fizetve, átvétel, előtt, telefonon, értesítve, vevő, kérésére, módosítva, új, cím, megadva, raktáron, nincs, készlet, hétfőn, érkezik, törékeny, áru, óvatosan, kezelendő",
    ),
    "cs": dict(
        first="Jiří, Tomáš, Kateřina, Lukáš, Věra, Zdeněk, Šárka, Ondřej, Lucie, František, Božena, Jaroslav, Růžena, Matěj, Alžběta, Vojtěch, Markéta, Štěpán",
        last="Novák, Svoboda, Dvořák, Černý, Procházka, Kučera, Veselý, Horák, Němec, Pokorný, Růžička, Beneš, Fiala, Sedláček, Doležal, Zeman, Kolář, Krejčí, Navrátil, Čermák",
        city="Plzeň, Olomouc, Liberec, České Budějovice, Hradec Králové, Ústí nad Labem, Pardubice, Zlín, Havířov, Kladno, Most, Opava, Frýdek-Místek, Karviná, Jihlava, Teplice, Děčín, Přerov",
        street="{w} {n}", road="Dlouhá, Nádražní, Školní, Zahradní, Husova, Komenského, Lipová, Polní, Na Příkopě, Vinohradská",
        suffix="s.r.o., a.s., v.o.s.",
        words="zásilka, dorazila, pozdě, zákazník, žádá, vrácení, peněz, poškozený, obal, faktura, zaplacena, převodem, nová, adresa, volat, předem, křehké, zboží, není, skladem, doručeno, sousedovi, příští, týden",
    ),
    "fr": dict(
        first="Chloé, Léa, François, Hélène, Jérôme, Benoît, Zoé, Anaïs, Rémi, Thérèse, Gaël, Noémie, Frédéric, Océane, Loïc, Agnès, Mathéo, Joël, Camille, Lucas",
        last="Lefèvre, Durand, Moreau, Hébert, Gauthier, Béranger, Lemaître, Français, Desprès, Guérin, Côté, Noël, Fabre, Pélissier, Mercier, Garçon, Crépin, Rivière, Bouché, Giraud",
        city="Orléans, Besançon, Nîmes, Angoulême, Saint-Étienne, Béziers, Évreux, Châteauroux, Mâcon, Périgueux, Sète, Compiègne, Lyon, Bordeaux, Le Mans, Alès, Fréjus, Cholet, Vénissieux, Créteil",
        street="{n} rue {w}", road="de la République, Molière, du Marché, des Écoles, Victor Hugo, du Général Leclerc, de l'Église, Pasteur, des Frères Lumière, du Château",
        suffix="SARL, SAS, SA, et Fils",
        words="livraison, retardée, client, prévenu, par, téléphone, colis, abîmé, retourné, à, l'entrepôt, facture, réglée, chèque, reçu, numéro, erroné, étage, très, fragile, déjà, payé, à vérifier, après, midi",
    ),
    "es": dict(
        first="José, María, Andrés, Lucía, Ramón, Sofía, Martín, Inés, Joaquín, Begoña, Raúl, Mónica, Iván, Belén, Óscar, Verónica, Adrián, Rocío, Hernán, Carlos",
        last="García, Rodríguez, Martínez, López, Pérez, Gómez, Núñez, Ibáñez, Muñoz, Jiménez, Álvarez, Romero, Vázquez, Peña, Ortiz, Marín, Castaño, Suárez, Medina, Sáez",
        city="Málaga, Córdoba, León, Cádiz, Logroño, A Coruña, Cáceres, Almería, Jaén, Ávila, Mérida, Castellón, Gijón, Bogotá, Medellín, Asunción, Santander, San Sebastián, Mazatlán, Querétaro",
        street="Calle {w} {n}", road="Mayor, de la Constitución, San José, del Olmo, Colón, Peñalver, de la Montaña, Gran Vía, Jardín, Reina Sofía",
        suffix="S.L., S.A., e Hijos",
        words="envío, retrasado, cliente, avisó, dirección, incorrecta, devolución, recibida, pagó, con, tarjeta, paquete, dañado, llamar, después, mañana, próximo, día, artículo, frágil, señal, número, equivocado",
    ),
    "de": dict(
        first="Jürgen, Jörg, Günther, Käthe, Björn, Sören, Hannelore, Götz, Bärbel, Lukas, Rüdiger, Heike, Ömer, Uwe, Anja, Matthäus",
        last="Müller, Schäfer, Krüger, Schröder, Köhler, König, Böhm, Jäger, Günther, Weber, Möller, Hübner, Lübke, Schütz, Förster, Bäcker, Vogel, Krämer, Döring, Zöllner",
        city="München, Köln, Düsseldorf, Nürnberg, Lübeck, Saarbrücken, Göttingen, Würzburg, Tübingen, Osnabrück, Münster, Zürich, Bremen, Jülich, Görlitz, Fürth, Mönchengladbach, Bad Kötzting",
        street="{w} {n}", road="Bahnhofsallee, Mühlenweg, Schützenplatz, Am Römerhügel, Königsallee, Goetheplatz, Brückenweg, Lindenallee, Büchnerweg, Hölderlinweg",
        suffix="GmbH, AG, KG, GmbH & Co. KG",
        words="Lieferung, verspätet, Kunde, möchte, Rückgabe, Paket, beschädigt, Gebühr, erstattet, Prüfung, läuft, Rückruf, nächste, Woche, zurück, an, das, Lager, für, später, geändert, Tür, Schlüssel",
    ),
    "pt": dict(
        first="João, Inês, António, Conceição, Gonçalo, Luís, Mónica, Tomás, Lídia, Sérgio, Fátima, André, Débora, Flávio, Patrícia, Vitória",
        last="Gonçalves, Araújo, Simões, Magalhães, Conceição, Falcão, Guimarães, Antunes, Brandão, Câmara, Leitão, Sampaio, Assunção, Mourão, Teixeira, Galvão",
        city="São Paulo, Brasília, Belém, Goiânia, Florianópolis, Maceió, Évora, Setúbal, Guimarães, Covilhã, Niterói, São Luís, Cuiabá, Porto, Lisboa, Santarém, Portimão, Macapá",
        street="Rua {w}, {n}", road="da Conceição, São João, das Flores, Dom Luís, do Comércio, da Estação, Camões, da Independência",
        suffix="Lda, S.A., e Irmãos",
        words="entrega, atrasada, não, recebeu, devolução, endereço, incorreto, cartão, recusado, pagamento, à, vista, atenção, frágil, próxima, semana, número, está, também, português, última, opção",
    ),
    "ro": dict(
        first="Ștefan, Ioană, Andreea, Mădălina, Răzvan, Cătălin, Bogdan, Ionuț, Gheorghiță, Crină, Lăcrămioara, Vlăduț",
        last="Ionescu, Mureșan, Lungu, Bălan, Pătrașcu, Țurcanu, Știrbei, Căpraru, Dobrotă, Negoiță, Sârbu, Munteanu, Brătianu, Năstase",
        city="Iași, Timișoara, Brașov, Constanța, Galați, Ploiești, Bacău, Pitești, Târgu Mureș, Bistrița, Focșani, Reșița, Călărași, Oradea",
        street="Strada {w} {n}", road="Mihai Viteazul, Păcii, Grădinii, Florilor, Unirii, Ștefan cel Mare, Școlii, Fântânii",
        suffix="SRL, SA, PFA",
        words="livrare, întârziată, clientul, a, sunat, colet, deteriorat, adresă, greșită, plată, în, avans, retur, la, depozit, săptămâna, viitoare, factură, trimisă, fără, răspuns",
    ),
    "vi": dict(
        first="Hương, Dũng, Thảo, Tuấn, Ngọc, Hiếu, Phượng, Quốc, Thùy, Trường, Lệ, Hạnh, Tuyết, Sơn",
        last="Nguyễn, Trần, Lê, Phạm, Huỳnh, Vũ, Võ, Bùi, Hồ, Ngô, Dương, Lý",
        city="Hà Nội, Huế, Cần Thơ, Hải Phòng, Biên Hòa, Thủ Dầu Một, Quy Nhơn, Hạ Long, Vũng Tàu, Mỹ Tho, Thái Nguyên, Buôn Ma Thuột",
        street="{n} {w}", road="Lê Lợi, Trần Phú, Nguyễn Huệ, Hai Bà Trưng, Quang Trung, Lý Thường Kiệt, Phan Chu Trinh",
        suffix="JSC, Co., Corp",
        words="giao, hàng, chậm, khách, yêu, cầu, hoàn, tiền, sai, số, nhà, gọi, lại, sau, kho, hết, thanh, toán, rồi, mới, cập, nhật",
    ),
    # Letters such as ł and ø do not split into a base letter plus an accent.
    "pl": dict(
        first="Paweł, Łukasz, Małgorzata, Michał, Agnieszka, Grażyna, Stanisław, Zbigniew, Bożena, Rafał, Józef, Jędrzej",
        last="Wójcik, Kamiński, Dąbrowski, Zieliński, Szymański, Woźniak, Kozłowski, Jabłoński, Krawczyk, Górski, Pawłowski, Głowacki, Wróbel, Zając",
        city="Łódź, Kraków, Wrocław, Poznań, Gdańsk, Białystok, Częstochowa, Toruń, Rzeszów, Bielsko-Biała, Zielona Góra, Elbląg, Gorzów Wielkopolski, Płock",
        street="ul. {w} {n}", road="Długa, Królewska, Piłsudskiego, Słowackiego, Mickiewicza, Świętokrzyska, Żeromskiego, Szkolna",
        suffix="Sp. z o.o., S.A., Sp. j.",
        words="przesyłka, opóźniona, klient, prosi, o, zwrot, uszkodzone, pudełko, faktura, zapłacona, przelewem, nowy, adres, dzwonić, przed, dostawą, następny, tydzień, brak, części, wysłano, później",
    ),
    "da": dict(
        first="Søren, Jørgen, Åse, Bjørn, Kåre, Mette, Lærke, Rasmus, Bølle, Kirstine, Asbjørn, Gøran",
        last="Sørensen, Jørgensen, Møller, Nørgaard, Kjær, Østergaard, Holm, Lærkegård, Bødker, Skår, Hansen, Bæk",
        city="Århus, Ålborg, Køge, Helsingør, Næstved, Sønderborg, Holbæk, Tønder, Malmö, Tromsø, Ålesund, Bodø, Odense, Hjørring",
        street="{w} {n}", road="Østergade, Nørregade, Strandvejen, Søndergade, Kongevej, Møllevej, Kirkestræde, Åboulevarden",
        suffix="A/S, ApS, AS",
        words="levering, forsinket, kunden, ønsker, pengene, tilbage, pakke, ødelagt, på, lager, næste, uge, forkert, størrelse, betalt, før, afsendelse, ringe, først, både, kører, også",
    ),
}
LANGUAGES = {
    code: {key: _split(value) if key != "street" else value for key, value in lists.items()}
    for code, lists in LANGUAGES.items()
}

ACCENTED = ["hu", "cs", "fr", "es", "de", "pt", "ro", "vi", "pl", "da"]
# Languages where removing accents means the same in every tool.
SPLITTABLE = ["hu", "cs", "fr", "es", "de", "pt", "ro", "vi"]

ADJECTIVES = _split("Classic, Compact, Deluxe, Eco, Heavy Duty, Kids, Light, Outdoor, Premium, Slim, Smart, Travel, Vintage, Wireless")
MATERIALS = _split("Aluminium, Bamboo, Canvas, Ceramic, Cotton, Glass, Leather, Oak, Plastic, Steel, Wool")
ITEMS = _split("Backpack, Bottle, Chair, Desk Lamp, Frying Pan, Headphones, Jacket, Keyboard, Mug, Notebook, Pillow, Running Shoes, Shelf, Umbrella, Watch, Yoga Mat")
SIZES = _split("250 ml, 500 ml, 1.5 l, S, M, L, XL, 30 cm, 120x60, 2-pack, Set of 4, 14 inch")
DOMAINS = _split("example.com, example.org, mail.example.net, shop.example.com, office.example.org")
FOLDERS = _split("reports, exports, invoices, archive, uploads, backup, scans, contracts")
FILES = _split("summary, orders, stock_list, payroll, customer_export, price_update, minutes, ledger")
ENDINGS = _split("csv, pdf, xlsx, docx, txt, json")


def plain(text):
    """Lower-case ASCII version of a name, for e-mail addresses."""
    text = unicodedata.normalize("NFD", text)
    return "".join(c for c in text if c.isascii() and c.isalnum()).lower()


def _pick(rng, options, n):
    return [options[i] for i in rng.integers(0, len(options), n)]


def text(rng, n, style, languages=("en",)):
    """n strings in one style, each row in one of the given languages."""
    language = _pick(rng, list(languages), n)

    def word(key):
        return [LANGUAGES[l][key][int(r * len(LANGUAGES[l][key]))] for l, r in zip(language, rng.random(n))]

    number = rng.integers(1, 200, n).tolist()
    if style == "first name":
        out = word("first")
    elif style == "last name":
        out = word("last")
    elif style == "person":
        out = [f"{a} {b}" for a, b in zip(word("first"), word("last"))]
    elif style == "last, first":
        out = [f"{b}, {a}" for a, b in zip(word("first"), word("last"))]
    elif style == "city":
        out = word("city")
    elif style == "address":
        streets = [LANGUAGES[l]["street"].format(w=w, n=k) for l, w, k in zip(language, word("road"), number)]
        codes = rng.integers(1000, 99999, n).tolist()
        out = [f"{s}, {z} {c}" for s, z, c in zip(streets, codes, word("city"))]
    elif style == "company":
        out = [f"{a} {f}" if k % 3 else f"{a} {b} {f}"
               for a, b, f, k in zip(word("last"), word("last"), word("suffix"), number)]
    elif style == "note":
        out = _sentences(rng, language, n)
    elif style == "product":
        out = [f"{a} {m} {i} {s}" if k % 4 else f"{m} {i}" for a, m, i, s, k in zip(
            _pick(rng, ADJECTIVES, n), _pick(rng, MATERIALS, n), _pick(rng, ITEMS, n), _pick(rng, SIZES, n), number)]
    elif style == "email":
        out = [f"{plain(a)}.{plain(b)}{k if k % 2 else ''}@{d}"
               for a, b, k, d in zip(word("first"), word("last"), number, _pick(rng, DOMAINS, n))]
    elif style == "path":
        years = rng.integers(2015, 2026, n).tolist()
        out = [f"{a}/{y}/{b}_{k:03d}.{e}" for a, y, b, k, e in zip(
            _pick(rng, FOLDERS, n), years, _pick(rng, FILES, n), number, _pick(rng, ENDINGS, n))]
    elif style == "sku":
        letters = "ABCDEFGHJKLMNPRSTVWXZ"
        first, second, last = (_pick(rng, letters, n) for _ in range(3))
        digits = rng.integers(100, 99999, n).tolist()
        out = [f"{a}{b}-{d}-{c}" for a, b, c, d in zip(first, second, last, digits)]
    else:
        raise ValueError(style)
    return as_text(out)


def _sentences(rng, language, n):
    lengths = rng.integers(3, 11, n).tolist()
    out = []
    for lang, length in zip(language, lengths):
        words = LANGUAGES[lang]["words"]
        chosen = [words[i] for i in rng.integers(0, len(words), length)]
        sentence = " ".join(chosen)
        out.append(sentence[0].upper() + sentence[1:])
    return out


def as_text(strings):
    """A numpy object array, so that masks and comparisons work as for numbers."""
    out = np.empty(len(strings), dtype=object)
    out[:] = strings
    return out


# ---------------------------------------------------------------- codes

# Every row is one meaning written in several code systems.
CODE_TABLES = {
    "country": [
        "HU HUN 348 Hungary", "DE DEU 276 Germany", "AT AUT 040 Austria", "FR FRA 250 France", "ES ESP 724 Spain",
        "IT ITA 380 Italy", "PL POL 616 Poland", "CZ CZE 203 Czechia", "SK SVK 703 Slovakia", "RO ROU 642 Romania",
        "SE SWE 752 Sweden", "DK DNK 208 Denmark", "IE IRL 372 Ireland", "PT PRT 620 Portugal", "GR GRC 300 Greece",
        "NL NLD 528 Netherlands", "BE BEL 056 Belgium", "FI FIN 246 Finland", "HR HRV 191 Croatia", "SI SVN 705 Slovenia",
    ],
    "status": [
        "pending P 10 open", "paid B 20 settled", "packed K 30 ready", "shipped T 40 in_transit", "delivered D 50 completed",
        "returned R 60 sent_back", "cancelled X 90 void", "on_hold H 15 blocked", "refunded F 70 credited",
    ],
    "payment": [
        "card CC 1 Visa/MC", "cash CA 2 Counter", "transfer BT 3 Wire", "voucher GV 4 Gift", "wallet EW 5 Phone",
        "cheque CQ 6 Paper", "invoice IN 7 Net30",
    ],
    "department": [
        "Sales D01 4100 Revenue", "Finance D02 4200 Accounts", "Marketing D03 4300 Brand", "Support D04 4400 Helpdesk",
        "Logistics D05 4500 Warehouse", "Legal D06 4600 Compliance", "Research D07 4700 Lab", "HR D08 4800 People",
        "IT D09 4900 Systems", "Purchasing D10 5000 Sourcing", "Production D11 5100 Factory", "Quality D12 5200 Audit",
    ],
    "currency": [
        "HUF 348 Forint Ft", "EUR 978 Euro €", "USD 840 Dollar $", "GBP 826 Pound £", "CHF 756 Franc Fr",
        "JPY 392 Yen ¥", "PLN 985 Zloty zł", "CZK 203 Koruna Kč", "SEK 752 Krona kr", "TRY 949 Lira ₺",
    ],
    "weekday": [
        "Mon 1 hétfő Monday", "Tue 2 kedd Tuesday", "Wed 3 szerda Wednesday", "Thu 4 csütörtök Thursday",
        "Fri 5 péntek Friday", "Sat 6 szombat Saturday", "Sun 7 vasárnap Sunday",
    ],
    "month": [
        "Jan 01 január I", "Feb 02 február II", "Mar 03 március III", "Apr 04 április IV", "May 05 május V", "Jun 06 június VI",
        "Jul 07 július VII", "Aug 08 augusztus VIII", "Sep 09 szeptember IX", "Oct 10 október X", "Nov 11 november XI",
        "Dec 12 december XII",
    ],
    "size": ["XS 34 extra_small T0", "S 36 small T1", "M 38 medium T2", "L 40 large T3", "XL 42 extra_large T4", "XXL 44 double_xl T5"],
    "priority": ["low 4 P4 minor", "normal 3 P3 routine", "high 2 P2 major", "urgent 1 P1 critical"],
    "colour": [
        "red R01 piros #FF0000", "blue B02 kék #0000FF", "green G03 zöld #008000", "black K04 fekete #000000",
        "white W05 fehér #FFFFFF", "yellow Y06 sárga #FFFF00", "brown N07 barna #A52A2A", "grey E08 szürke #808080",
        "orange O09 narancs #FFA500", "purple V10 lila #800080",
    ],
}
CODE_TABLES = {name: [row.split() for row in rows] for name, rows in CODE_TABLES.items()}

# Words for code columns where the change is only upper or lower case.
CODE_WORDS = _split(
    "active, closed, draft, expired, approved, rejected, archived, locked, manual, internal, external, online, "
    "retail, wholesale, partner, trial, monthly, yearly, basic, silver, gold, north, south, east, west, central"
)


def spread_codes(rng, n, k, at_least=5):
    """n indexes into k codes with uneven weights; every code is used `at_least` times."""
    weights = rng.dirichlet(np.full(k, rng.uniform(1, 6)))
    sure = np.repeat(np.arange(k), min(at_least, n // k))
    rest = rng.choice(k, n - len(sure), p=weights)
    return rng.permutation(np.concatenate([sure, rest]))


# ---------------------------------------------------------------- column names

NAMES = {
    "number": _split("amount, net_amount, gross_total, unit_price, balance, tax, discount, weight, distance, temperature, score, rate, usage, volume, pressure, cost, margin, exchange_value, height, duration, load, reading, latitude, share"),
    "count": _split("quantity, items, stock, visits, clicks, population, seats, units_sold, page_views, headcount, points, capacity"),
    "small": _split("rating, floor, grade, household_size, level, attempts, group_no, priority_no, doors, stars, zone"),
    "timestamp": _split("created_at, updated_at, order_time, logged_at, shipped_at, last_login, event_time, received, processed_at, checked_in, measured_at, closed_at"),
    "date": _split("order_date, due_date, birth_date, invoice_date, valid_from, valid_to, hired_on, delivery_date, posting_date, renewal_date"),
    "first name": _split("first_name, given_name, contact_first"),
    "last name": _split("last_name, surname, family_name"),
    "person": _split("customer_name, contact, full_name, driver, manager, author, account_owner"),
    "last, first": _split("employee, patient, member_name, attendee"),
    "city": _split("city, town, birthplace, branch, destination, origin"),
    "address": _split("address, shipping_address, billing_address, site_address"),
    "company": _split("company, supplier, vendor, employer, client, carrier"),
    "note": _split("comment, notes, remark, description, feedback"),
    "product": _split("product, item_name, article, title"),
    "email": _split("email, contact_email, login"),
    "path": _split("file_path, attachment, source_file"),
    "sku": _split("sku, serial_no, part_number, reference, ticket"),
    "code": _split("status, category, type, region, segment, channel, class, department, method, code"),
}


def column_name(rng, kind, taken, style):
    """A name that fits the content and is not in `taken` yet."""
    if style == "numbered":
        return f"c{len(taken) + 1:02d}"
    options = NAMES[kind]
    base = options[int(rng.integers(len(options)))]
    name, i = _styled(base, style), 2
    while name in taken:
        name, i = _styled(f"{base}_{i}", style), i + 1
    return name


def _styled(name, style):
    if style == "camel":
        first, *rest = name.split("_")
        return first + "".join(part.capitalize() for part in rest)
    if style == "upper":
        return name.upper()
    if style == "title":
        return name.replace("_", " ").capitalize()
    return name
