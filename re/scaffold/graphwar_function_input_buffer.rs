/// Character-indexed text and caret buffer modeling `LineEdit` token editing operations.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Buffer {
    chars: Vec<char>,
    caret: usize,
}

impl Buffer {
    /// Creates a buffer with the caret positioned at column `0`.
    pub fn new(text: &str) -> Self {
        Self {
            chars: text.chars().collect(),
            caret: 0,
        }
    }

    /// Creates a buffer with the caret positioned at the end of `text`.
    pub fn with_caret_at_end(text: &str) -> Self {
        let chars: Vec<char> = text.chars().collect();
        let caret = chars.len();
        Self { chars, caret }
    }

    /// Returns the buffer contents as a `String`.
    pub fn text(&self) -> String {
        self.chars.iter().collect()
    }

    /// Returns the caret position as a character index.
    pub fn caret(&self) -> usize {
        self.caret
    }

    /// Returns the number of characters in the buffer.
    pub fn len(&self) -> usize {
        self.chars.len()
    }

    /// Returns whether the buffer contains no characters.
    pub fn is_empty(&self) -> bool {
        self.chars.is_empty()
    }

    /// Moves the caret to the end of the buffer.
    pub fn move_caret_end(&mut self) {
        self.caret = self.chars.len();
    }

    /// Moves the caret to the start of the buffer.
    pub fn move_caret_home(&mut self) {
        self.caret = 0;
    }

    /// Moves the caret left by `n` characters, clamping at `0`.
    pub fn move_caret_left(&mut self, n: usize) {
        self.caret = self.caret.saturating_sub(n);
    }

    /// Moves the caret right by `n` characters, clamping at the end of the buffer.
    pub fn move_caret_right(&mut self, n: usize) {
        self.caret = (self.caret + n).min(self.chars.len());
    }

    /// Inserts `text` verbatim at the caret and advances the caret past the inserted characters.
    pub fn insert_text_at_caret(&mut self, text: &str) {
        let ins: Vec<char> = text.chars().collect();
        let n = ins.len();
        self.chars.splice(self.caret..self.caret, ins);
        self.caret += n;
    }

    /// Deletes up to `n` characters immediately before the caret and returns the count removed.
    pub fn delete_chars_at_caret(&mut self, n: usize) -> usize {
        let k = n.min(self.caret);
        let start = self.caret - k;
        self.chars.drain(start..self.caret);
        self.caret = start;
        k
    }

    /// Executes a deferred deletion plan produced by [`delete_chars_at_caret_plan`].
    pub fn run_plan(&mut self, plan: &[&'static str]) -> usize {
        assert!(
            plan.iter().all(|m| *m == BACKSPACE_METHOD),
            "deletion plan must only call delete_char_at_caret"
        );
        self.delete_chars_at_caret(plan.len())
    }
}

impl Buffer {
    /// Deletes one function token (or single character) to the left of the caret.
    pub fn delete_token_at_caret(&mut self) -> usize {
        let n = token_len_at_caret(&self.text(), self.caret);
        self.delete_chars_at_caret(n)
    }

    /// Deletes one function token (or single character) to the right of the caret by
    /// advancing the caret by `n` columns and deleting `n` characters backwards.
    pub fn delete_token_after_caret(&mut self) -> usize {
        let n = token_len_after_caret(&self.text(), self.caret);
        if n == 0 {
            return 0;
        }
        self.move_caret_right(n);
        self.delete_chars_at_caret(n)
    }
}
