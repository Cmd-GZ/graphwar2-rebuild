//! Converts preprocessed infix token streams into prefix (Polish) notation.
//!
//! Scans closed subranges for the lowest-precedence operator at the shallowest
//! parenthesis depth, resolving binary ties left-associatively and unary ties
//! right-associatively, and pads missing additive operands with `CONST(0.0)`.

use crate::{Function, Token};

// Shared precedence table with `FunctionToken::precedes`.
pub use crate::function_token::PRECEDENCE;

/// Bitmask of token tags that are not binary operators:
/// variables (`X`, `Y`, `DY`), unary minus, unary math functions, and `CONST`.
pub const MASK_NOT_BINARY: u64 = 0x3fe27;

/// Bitmask of token tags that are neither binary operators nor leaves-only:
/// [`MASK_NOT_BINARY`] unioned with left and right parentheses.
pub const MASK_NOT_BINARY_OR_BRACKET: u64 = 0xffe27;

/// Bitmask of leaf tokens (variables, constants, and parentheses) that terminate recursion.
pub const MASK_LEAF: u64 = 0xe0007;

/// In-place converter from preprocessed infix tokens to bracket-free prefix notation.
#[derive(Debug, Default, Clone)]
pub struct PolishNotationConverter {
    /// Preprocessed infix token sequence (including parenthesis tokens).
    pub input: Vec<Token>,
    /// Resulting prefix (Polish) token sequence without parenthesis tokens.
    pub output: Vec<Token>,
}

impl PolishNotationConverter {
    /// Converts a preprocessed infix token vector into prefix notation.
    pub fn to_polish_notation(input: Vec<Token>) -> Vec<Token> {
        let mut converter = Self { input, output: Vec::new() };
        if let Some(last) = converter.input.len().checked_sub(1) {
            converter.reorder_recursive(0, last);
        }
        converter.output
    }

    /// Recursively reorders the closed index range `[start, end]` into prefix order.
    fn reorder_recursive(&mut self, mut start: usize, end: usize) {
        if start > end {
            return;
        }
        loop {
            if start >= self.input.len() {
                return;
            }

            // Scan `[start, end]` for the weakest-binding token at the minimum bracket depth.
            let mut best: Option<usize> = None;
            let mut best_depth: i32 = i32::MAX;
            let mut depth: i32 = 0;
            let mut i = start;
            while i <= end {
                let token = self.input[i];
                match token {
                    Token::LEFT_BRACKET => depth += 1,
                    Token::RIGHT_BRACKET => depth -= 1,
                    _ => {
                        if depth < best_depth {
                            best = Some(i);
                            best_depth = depth;
                        } else if depth == best_depth {
                            if let Some(b) = best {
                                if take_new(&self.input[b], &token) {
                                    best = Some(i);
                                }
                            }
                        }
                    }
                }
                i += 1;
            }

            // Nothing selectable in this span (for example, empty parentheses).
            let Some(root) = best else { return };

            let root_tag = self.input[root].tag();
            self.output.push(self.input[root]);

            // Unary operators/functions only consume the right subrange iteratively.
            if is_unary_function(root_tag) || root_tag == Function::UnaryMinus {
                if root >= end {
                    return;
                }
                start = root + 1;
                continue;
            }

            // Leaf tokens have no children.
            if MASK_LEAF & (1u64 << (root_tag as u64)) != 0 {
                return;
            }

            // Binary operators recurse on left and right subranges; `+` and `-` pad empty branches with 0.
            let fills_with_zero = matches!(root_tag, Function::Add | Function::Sub);
            let len_before_left = self.output.len();
            if root > 0 {
                self.reorder_recursive(start, root - 1);
            }
            if fills_with_zero && self.output.len() == len_before_left {
                self.output.push(Token::CONST(0.0));
            }
            let len_before_right = self.output.len();
            self.reorder_recursive(root + 1, end);
            if fills_with_zero && self.output.len() == len_before_right {
                self.output.push(Token::CONST(0.0));
            }
            return;
        }
    }
}

/// Returns whether `tag` is one of the eight unary math functions (`sqrt` through `tan`).
fn is_unary_function(tag: Function) -> bool {
    (Function::Sqrt as u64..=Function::Tan as u64).contains(&(tag as u64))
}

/// Determines whether `new` should replace `best` as the root candidate at equal bracket depth.
///
/// Binary-vs-binary comparisons replace on equal or lower precedence (`!new.precedes(best)`),
/// yielding left-associativity (including exponentiation). All other combinations require
/// strictly looser binding (`best.precedes(new)`), keeping the earliest unary operator.
fn take_new(best: &Token, new: &Token) -> bool {
    let new_is_binary = MASK_NOT_BINARY & (1u64 << new.tag() as u64) == 0;
    let best_is_binary = MASK_NOT_BINARY_OR_BRACKET & (1u64 << best.tag() as u64) == 0;
    if new_is_binary && best_is_binary {
        !new.precedes(best)
    } else {
        best.precedes(new)
    }
}
