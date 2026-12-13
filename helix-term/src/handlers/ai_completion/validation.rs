//! Parse immutable snapshots off the editor thread before showing predictions.

use helix_core::{
    syntax::{Loader, Syntax},
    Language, Rope,
};
use std::{collections::HashSet, ops::RangeInclusive};

pub(super) const MAX_SOURCE_BYTES: usize = 128 * 1024;

fn valid(syntax: &Syntax, changed: RangeInclusive<u32>) -> Option<bool> {
    let mut layers = HashSet::new();
    // Insertion text is capped separately. Inspect every affected byte so a
    // newly introduced script/style injection is checked even when its tags
    // and the cursor itself belong to the surrounding language.
    for point in changed {
        layers.extend(syntax.layers_for_byte_range(point, point));
        if layers.len() > 16 {
            return None;
        }
    }
    let mut pending = Vec::new();
    for layer in layers {
        pending.push(syntax.layer(layer).tree()?.root_node());
    }
    for _ in 0..20_000 {
        let Some(node) = pending.pop() else {
            return Some(true);
        };
        if node.kind() == "ERROR" || node.is_missing() {
            return Some(false);
        }
        // Bound both traversal time and temporary storage for wide trees.
        for child in node.children().take(20_001) {
            if pending.len() >= 20_000 {
                return None;
            }
            pending.push(child);
        }
    }
    None
}

/// Whether the source parses cleanly around `insertion` placed at `cursor`.
fn parses(
    source: &Rope,
    cursor: usize,
    insertion: &str,
    language: Language,
    loader: &Loader,
) -> Option<bool> {
    let start = source.char_to_byte(cursor) as u32;
    let mut proposed = source.clone();
    proposed.insert(cursor, insertion);
    Syntax::new(proposed.slice(..), language, loader)
        .ok()
        .and_then(|syntax| valid(&syntax, start..=start + insertion.len() as u32))
}

/// The insertion to show, or `None` when it must be withheld.
///
/// A model sometimes repeats the member separator that already stands beside
/// the cursor, as in `value.` completed with `.name`. `->` and `::` are never
/// doubled in valid code and are removed outright. A doubled `.` can be a
/// range, so it is removed only when that alone makes the code parse.
pub(super) fn accept(
    source: Rope,
    cursor: usize,
    insertion: &str,
    language: Language,
    loader: &Loader,
    predicting: bool,
) -> Option<String> {
    let mut insertion = insertion;
    if !predicting && source.len_bytes() <= MAX_SOURCE_BYTES && cursor <= source.len_chars() {
        let before = source.slice(cursor.saturating_sub(2)..cursor).to_string();
        let after = source
            .slice(cursor..(cursor + 2).min(source.len_chars()))
            .to_string();
        for separator in ["->", "::"] {
            if before.ends_with(separator) {
                insertion = insertion.strip_prefix(separator).unwrap_or(insertion);
            }
            if after.starts_with(separator) {
                insertion = insertion.strip_suffix(separator).unwrap_or(insertion);
            }
        }
        if insertion.trim().is_empty() {
            return None;
        }
        let leading = usize::from(before.ends_with('.') && insertion.starts_with('.'));
        let trailing = usize::from(after.starts_with('.') && insertion.ends_with('.'));
        if leading + trailing > 0
            && parses(&source, cursor, insertion, language, loader) != Some(true)
        {
            let repaired = [(leading, trailing), (leading, 0), (0, trailing)]
                .into_iter()
                .filter(|(leading, trailing)| leading + trailing < insertion.len())
                .map(|(leading, trailing)| &insertion[leading..insertion.len() - trailing])
                .find(|variant| {
                    !variant.trim().is_empty()
                        && parses(&source, cursor, variant, language, loader) == Some(true)
                });
            if let Some(repaired) = repaired {
                return Some(repaired.to_owned());
            }
        }
    }
    check(source, cursor, insertion, language, loader, predicting).then(|| insertion.to_owned())
}

fn check(
    source: Rope,
    cursor: usize,
    insertion: &str,
    language: Language,
    loader: &Loader,
    predicting: bool,
) -> bool {
    if source.len_bytes() > MAX_SOURCE_BYTES || cursor > source.len_chars() {
        return true;
    }
    let start = source.char_to_byte(cursor) as u32;
    match parses(&source, cursor, insertion, language, loader) {
        Some(true) => true,
        Some(false) => {
            !predicting
                && Syntax::new(source.slice(..), language, loader)
                    .ok()
                    .and_then(|syntax| valid(&syntax, start..=start))
                    != Some(true)
        }
        None => !predicting,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn repeated_member_separator_is_dropped_only_to_fix_a_syntax_error() {
        let loader = helix_core::config::default_lang_loader();
        for (language, prefix, suffix, insertion, expected) in [
            (
                "python",
                "def clean(record):\n    return record.",
                "\n",
                ".rstrip(\"\\r\\n\")",
                Some("rstrip(\"\\r\\n\")"),
            ),
            (
                "python",
                "def add(groups, user, value):\n    groups.",
                ".append(value)\n",
                ".setdefault(user, []).",
                Some("setdefault(user, [])"),
            ),
            (
                "python",
                "def add(groups, user, value):\n    groups.",
                ".append(value)\n",
                "setdefault(user, []).",
                Some("setdefault(user, [])"),
            ),
            (
                "cpp",
                "int width(const Box* box) { return box->",
                "; }\n",
                "->width",
                Some("width"),
            ),
            (
                "cpp",
                "int larger() { return std::",
                "(1, 2); }\n",
                "::max",
                Some("max"),
            ),
            // Valid as written: a range is not a repeated separator.
            (
                "rust",
                "fn count() { for _ in 0.",
                " {} }\n",
                ".10",
                Some(".10"),
            ),
            (
                "python",
                "def clean(record):\n    return record.",
                "\n",
                "rstrip()",
                Some("rstrip()"),
            ),
            // No separator to remove, so a new error is still withheld.
            ("python", "x = 1 ", "\n", "+ * 2", None),
        ] {
            let source = Rope::from(format!("{prefix}{suffix}"));
            assert_eq!(
                accept(
                    source,
                    prefix.chars().count(),
                    insertion,
                    loader.language_for_name(language).unwrap(),
                    &loader,
                    false
                )
                .as_deref(),
                expected,
                "{language}: {prefix}{insertion}{suffix}"
            );
        }
    }

    #[test]
    fn syntax_guard_rejects_new_errors_without_blocking_partial_input() {
        let loader = helix_core::config::default_lang_loader();
        for (language, prefix, suffix, insertion, predicting, expected) in [
            ("python", "def positives(values):\n    result = []\n    # Use an explicit for loop to append strictly positive values to result, then return result.\n    ", "\n", "for value in values:\n        if value > 0:\n            result.append(value)\n    return result", true, true),
            (
                "html",
                "<div>hi</div>\n",
                "\n",
                "<script>function f(){return + * 2;}</script>",
                false,
                false,
            ),
            (
                "html",
                "<script>\nfunction f(x) {\n    return x ",
                ";\n}\n</script>\n",
                "+ * 2",
                false,
                false,
            ),
            ("python", "x = 1 ", "\n", "+ * 2", false, false),
            ("python", "x = 1 ", "\n", "+ 2", false, true),
            ("python", "x = ", "\n", "1", false, true),
            ("python", "def f(x):\n    ", "\n", "return x", true, true),
            (
                "python",
                "def f(x):\n    ",
                "\n",
                "return + * 2",
                true,
                false,
            ),
            ("cpp", "int f(){ return 1 ", "; }\n", "+ / 2", false, false),
            ("cpp", "int f(){ return 1 ", "; }\n", "+ 2", false, true),
        ] {
            let source = Rope::from(format!("{prefix}{suffix}"));
            assert_eq!(
                check(
                    source,
                    prefix.chars().count(),
                    insertion,
                    loader.language_for_name(language).unwrap(),
                    &loader,
                    predicting
                ),
                expected,
                "{language}: {prefix}{insertion}{suffix}"
            );
        }
    }
}
