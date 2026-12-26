//! Scene-tree lookup utilities for finding descendant Godot nodes by name or by type.

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_nodes_model.rs");

/// Namespace for Godot scene-tree node lookup helpers.
#[cfg(feature = "gdext-bindings")]
pub struct GraphwarNodes;

#[cfg(feature = "gdext-bindings")]
impl GraphwarNodes {
    /// Searches from the scene tree's root `Window` for the first descendant named `name` of type `T`.
    ///
    /// Panics if `node` is not inside an active scene tree with a root window.
    pub fn get_node_by_name<T>(
        node: godot::obj::Gd<godot::classes::Node>,
        name: &str,
    ) -> Option<godot::obj::Gd<T>>
    where
        T: godot::obj::Inherits<godot::classes::Node>,
    {
        let root = node.get_tree().get_root().unwrap().upcast::<godot::classes::Node>();
        Self::get_node_by_name_rec::<T>(root, name)
    }

    /// Searches descendants of `node` (excluding `node` itself) for the first node named `name` of type `T`.
    pub fn get_child_node_by_name<T>(
        node: godot::obj::Gd<godot::classes::Node>,
        name: &str,
    ) -> Option<godot::obj::Gd<T>>
    where
        T: godot::obj::Inherits<godot::classes::Node>,
    {
        Self::get_node_by_name_rec::<T>(node, name)
    }

    /// Recursively searches `root`'s children in pre-order DFS for a node named `name` that casts to `T`.
    ///
    /// If a node matches `name` but fails `try_cast::<T>()`, traversal continues into its children.
    pub fn get_node_by_name_rec<T>(
        root: godot::obj::Gd<godot::classes::Node>,
        name: &str,
    ) -> Option<godot::obj::Gd<T>>
    where
        T: godot::obj::Inherits<godot::classes::Node>,
    {
        let children = root.get_children();
        for child in children.iter_shared() {
            if child.get_name().to_string() == name {
                if let Ok(casted) = child.clone().try_cast::<T>() {
                    return Some(casted);
                }
            }
            if let Some(found) = Self::get_node_by_name_rec::<T>(child, name) {
                return Some(found);
            }
        }
        None
    }

    /// Recursively collects all descendants of `root` (excluding `root` itself) that cast to `T` in pre-order DFS.
    pub fn get_node_by_type_rec<T>(
        root: godot::obj::Gd<godot::classes::Node>,
    ) -> Vec<godot::obj::Gd<T>>
    where
        T: godot::obj::Inherits<godot::classes::Node>,
    {
        let mut out = Vec::new();
        let children = root.get_children();
        for child in children.iter_shared() {
            if let Ok(casted) = child.clone().try_cast::<T>() {
                out.push(casted);
            }
            out.extend(Self::get_node_by_type_rec::<T>(child));
        }
        out
    }
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_nodes::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_nodes.rs"]
mod tests;
