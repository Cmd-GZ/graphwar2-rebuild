//! Compare original and rearranged module items before macro expansion.
//! cfg on an impl applies to every item, as does cfg on each item separately.
use quote::{quote, ToTokens};
use std::{env, fs, mem, path::Path};
use syn::{Attribute, ImplItem, Item};

#[derive(PartialEq, Eq, PartialOrd, Ord, Debug)]
struct Entry {
    declaration: String,
    gates: Vec<String>,
    registered: bool,
    name: Option<String>,
}

fn take_cfg(attrs: &mut Vec<Attribute>, gates: &mut Vec<String>) {
    attrs.retain(|attr| {
        if attr.path().is_ident("cfg") {
            gates.push(attr.to_token_stream().to_string());
            false
        } else {
            true
        }
    });
}

fn entries(code: &str) -> Vec<Entry> {
    let file = syn::parse_file(code).unwrap();
    assert!(file.shebang.is_none());
    let mut out = vec![];
    let plain = |declaration: String| Entry {
        declaration,
        gates: vec![],
        registered: false,
        name: None,
    };
    for attr in file.attrs {
        out.push(plain(quote!(#attr).to_string()));
    }
    for item in file.items {
        let Item::Impl(mut block) = item else {
            out.push(plain(quote!(#item).to_string()));
            continue;
        };
        assert!(!block.items.is_empty(), "empty impl");
        let mut parent = vec![];
        take_cfg(&mut block.attrs, &mut parent);
        let mut registered = false;
        block.attrs.retain(|a| {
            if a.path().is_ident("godot_api") && matches!(&a.meta, syn::Meta::Path(_)) {
                assert!(!registered);
                registered = true;
                false
            } else {
                true
            }
        });
        for mut child in mem::take(&mut block.items) {
            let mut gates = parent.clone();
            let name = match &mut child {
                ImplItem::Fn(method) => {
                    take_cfg(&mut method.attrs, &mut gates);
                    Some(method.sig.ident.to_string())
                }
                _ => None,
            };
            gates.sort();
            out.push(Entry {
                declaration: quote!(#block #child).to_string(),
                gates,
                registered,
                name,
            });
        }
    }
    out.sort();
    out
}

fn main() {
    let mut args = env::args().skip(1);
    let base = args.next().unwrap();
    let candidate = args.next().unwrap();
    let mut counts = (0, 0, 0);
    for module in args {
        let load = |dir: &str| entries(&fs::read_to_string(Path::new(dir).join(&module)).unwrap());
        let mut before = load(&base);
        let after = load(&candidate);
        // This private helper alone leaves the godot_api impl.
        if module == "player_showcase.rs" {
            let mut helpers = before
                .iter_mut()
                .filter(|e| e.name.as_deref() == Some("live_root"));
            let item = helpers.next().expect("private helper");
            assert!(helpers.next().is_none());
            assert!(item.registered);
            item.registered = false;
            before.sort();
        }
        assert_eq!(before, after, "{module}");
        counts.0 += 1;
        counts.1 += after.len();
        counts.2 += after.iter().filter(|e| e.name.is_some()).count();
    }
    assert_eq!(counts, (6, 224, 80));
    println!(
        "{} files, {} items including {} methods",
        counts.0, counts.1, counts.2
    );
}

#[test]
fn detect_body_signature_cfg_and_registration() {
    let expected = entries("#[cfg(unix)] impl A { fn f()->i32{0} }");
    assert_eq!(expected, entries("impl A { #[cfg(unix)] fn f()->i32{0} }"));
    for different in [
        "#[cfg(unix)] impl A { fn f()->i32{1} }",
        "#[cfg(unix)] impl A { fn f()->u32{0} }",
        "#[cfg(windows)] impl A { fn f()->i32{0} }",
        "#[cfg(unix)] #[godot_api] impl A { fn f()->i32{0} }",
        "#[cfg(unix)] impl B { fn f()->i32{0} }",
        "#[cfg(unix)] impl A { fn f()->i32{0} fn f()->i32{0} }",
    ] {
        assert_ne!(expected, entries(different));
    }
}
