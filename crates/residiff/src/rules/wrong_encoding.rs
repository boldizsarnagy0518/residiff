//! Text saved as UTF-8 and read as an older encoding: `Győr` becomes `GyĹ‘r`.

use serde_json::{Value as Json, json};

use super::{Change, Rule, Side, worth_testing};
use crate::value::Value;

pub fn propose(changes: &[Change]) -> Vec<Box<dyn Rule>> {
    let mut rules = Vec::new();
    for side in Side::BOTH {
        for encoding in [
            Encoding::Windows1252,
            Encoding::Windows1250,
            Encoding::Latin1,
        ] {
            rules.push(WrongEncoding { encoding, side });
        }
    }
    worth_testing(rules, changes)
}

#[derive(Clone, Copy)]
enum Encoding {
    Windows1252,
    Windows1250,
    Latin1,
}

/// Bytes 128 to 159 in Windows-1252. The other bytes are the same as in Latin-1.
/// `\u{fffd}` marks bytes that have no meaning in the encoding.
#[rustfmt::skip]
const WINDOWS_1252: [char; 32] = [
    '€', '\u{fffd}', '‚', 'ƒ', '„', '…', '†', '‡', 'ˆ', '‰', 'Š', '‹', 'Œ', '\u{fffd}', 'Ž', '\u{fffd}',
    '\u{fffd}', '‘', '’', '“', '”', '•', '–', '—', '˜', '™', 'š', '›', 'œ', '\u{fffd}', 'ž', 'Ÿ',
];

/// Bytes 128 to 255 in Windows-1250, used in Central Europe.
#[rustfmt::skip]
const WINDOWS_1250: [char; 128] = [
    '€', '\u{fffd}', '‚', '\u{fffd}', '„', '…', '†', '‡', '\u{fffd}', '‰', 'Š', '‹', 'Ś', 'Ť', 'Ž', 'Ź',
    '\u{fffd}', '‘', '’', '“', '”', '•', '–', '—', '\u{fffd}', '™', 'š', '›', 'ś', 'ť', 'ž', 'ź',
    '\u{a0}', 'ˇ', '˘', 'Ł', '¤', 'Ą', '¦', '§', '¨', '©', 'Ş', '«', '¬', '\u{ad}', '®', 'Ż',
    '°', '±', '˛', 'ł', '´', 'µ', '¶', '·', '¸', 'ą', 'ş', '»', 'Ľ', '˝', 'ľ', 'ż',
    'Ŕ', 'Á', 'Â', 'Ă', 'Ä', 'Ĺ', 'Ć', 'Ç', 'Č', 'É', 'Ę', 'Ë', 'Ě', 'Í', 'Î', 'Ď',
    'Đ', 'Ń', 'Ň', 'Ó', 'Ô', 'Ő', 'Ö', '×', 'Ř', 'Ů', 'Ú', 'Ű', 'Ü', 'Ý', 'Ţ', 'ß',
    'ŕ', 'á', 'â', 'ă', 'ä', 'ĺ', 'ć', 'ç', 'č', 'é', 'ę', 'ë', 'ě', 'í', 'î', 'ď',
    'đ', 'ń', 'ň', 'ó', 'ô', 'ő', 'ö', '÷', 'ř', 'ů', 'ú', 'ű', 'ü', 'ý', 'ţ', '˙',
];

const NO_MEANING: char = '\u{fffd}';

impl Encoding {
    fn name(self) -> &'static str {
        match self {
            Encoding::Windows1252 => "windows-1252",
            Encoding::Windows1250 => "windows-1250",
            Encoding::Latin1 => "latin-1",
        }
    }

    fn character(self, byte: u8) -> char {
        match (self, byte) {
            (Encoding::Windows1252, 128..160) => WINDOWS_1252[usize::from(byte) - 128],
            (Encoding::Windows1250, 128..) => WINDOWS_1250[usize::from(byte) - 128],
            // In Latin-1, the number of a byte is the number of its character.
            _ => char::from(byte),
        }
    }

    /// Is `after` what a program shows if it reads the UTF-8 bytes of `before` in this encoding?
    fn turns(self, before: &str, after: &str) -> bool {
        let mut found = after.chars();
        for byte in before.bytes() {
            let Some(found) = found.next() else {
                return false;
            };
            let expected = self.character(byte);
            // For bytes without a meaning, some programs show a replacement character and others keep the
            // byte as it is.
            if found != expected && !(expected == NO_MEANING && found == char::from(byte)) {
                return false;
            }
        }
        found.next().is_none()
    }
}

struct WrongEncoding {
    encoding: Encoding,
    side: Side,
}

impl Rule for WrongEncoding {
    fn name(&self) -> &'static str {
        "wrong_encoding"
    }

    fn params(&self) -> Json {
        json!({"applied_to": self.side.name()})
    }

    fn describe(&self) -> String {
        format!(
            "{} texts are UTF-8 read in another encoding",
            self.side.name()
        )
    }

    /// Many texts look the same in all three encodings. Then the report names all that fit.
    fn variant(&self) -> Option<&str> {
        Some(self.encoding.name())
    }

    fn explains(&self, old: &Value, new: &Value) -> bool {
        let (before, after) = self.side.before_and_after(old, new);
        match (before.as_text(), after.as_text()) {
            (Some(before), Some(after)) => self.encoding.turns(before, after),
            _ => false,
        }
    }

    fn expects_change(&self, value: &Value) -> bool {
        value.as_text().is_some_and(|text| !text.is_ascii())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_examples() {
        assert!(Encoding::Windows1252.turns("Zoë", "ZoÃ«"));
        assert!(Encoding::Latin1.turns("Zoë", "ZoÃ«"));
        assert!(Encoding::Windows1250.turns("Győr", "GyĹ‘r"));
        assert!(!Encoding::Windows1252.turns("Győr", "GyĹ‘r"));
        assert!(!Encoding::Windows1252.turns("Zoë", "Zoë"));
    }

    #[test]
    fn bytes_without_a_meaning() {
        // `Á` ends in byte 0x81, which Windows-1252 does not define.
        assert!(Encoding::Windows1252.turns("Á", "Ã\u{fffd}"));
        assert!(Encoding::Windows1252.turns("Á", "Ã\u{81}"));
        assert!(!Encoding::Windows1252.turns("Á", "Ãx"));
    }
}
