"""Counterexamples for the module-level name audit."""

import unittest

from project_types import declarations, paths


class ProjectTypes(unittest.TestCase):
    def test_reexport_does_not_hoist_the_original_declaration(self):
        src = """pub mod particles {
    pub struct EffectData;
    pub struct Particle;
}
pub use particles::{EffectData, Particle as EffectParticle};
pub type EffectParticle = Particle;
"""
        self.assertEqual(
            list(declarations(src)),
            [
                ("EffectData", "struct", 2, True, False),
                ("Particle", "struct", 3, True, False),
            ],
        )

    def test_strings_comments_methods_and_macro_inputs_are_not_module_types(self):
        src = """// struct Spurious;
pub struct EffectParticle {}
const TEXT: &str = r#"} enum FalsePositive { X }"#;
#[cfg(feature = "client")]
pub struct Generic<T>(T);
impl<T> Generic<T> { fn run() { struct Nested; } }
create! { enum Generated { A } }
enum Next { Val }
"""
        self.assertEqual(
            list(declarations(src)),
            [
                ("EffectParticle", "struct", 2, False, False),
                ("Generic", "struct", 5, False, True),
                ("run", "fn", 6, True, False),
                ("Nested", "struct", 6, True, False),
                ("Generated", "enum", 7, True, False),
                ("Next", "enum", 8, False, False),
            ],
        )

    def test_ambiguous_tokens_do_not_declare_coverage(self):
        for src in ("struct A {", "fn test() {]}", "/* /* */ struct A; */"):
            with self.subTest(src=src), self.assertRaises(ValueError):
                list(declarations(src))

    def test_owner_path_is_weaker_than_a_type_argument(self):
        key = "effect_drawer::EffectData"
        owner = f"graphwarrust::{key}::new"
        typed = f"alloc::vec::Vec<graphwarrust::{key}>"
        modules = {"effect_drawer"}
        ts, os, _ = paths("android", [owner], modules)
        self.assertEqual((ts, os), ({}, {key: owner}))
        ts, os, _ = paths("android", [typed, owner], modules)
        self.assertEqual((ts, os), ({key: typed}, {}))


if __name__ == "__main__":
    unittest.main()
