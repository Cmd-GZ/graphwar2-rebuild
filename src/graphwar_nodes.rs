//! Scene-tree lookup utilities for finding descendant Godot nodes by name or by type.

/// Engine-agnostic tree interface used to test recursive node traversal without Godot bindings.
pub trait SceneTree: Sized {
    /// Returns the number of direct child nodes.
    fn child_count(&self) -> usize;
    /// Returns the direct child at `index` by value.
    fn child(&self, index: usize) -> Self;
    /// Returns the node's display name as a `String`.
    fn node_name(&self) -> String;
}

/// Searches `node`'s descendants in pre-order DFS for the first node named `target` that casts to `T`.
///
/// `node` itself is not tested. If a descendant's name matches `target` but `cast` returns `None`,
/// traversal continues into that descendant's subtree.
pub fn get_node_by_name_rec<N, T>(
    node: &N,
    target: &str,
    cast: impl Fn(&N) -> Option<T>,
) -> Option<T>
where
    N: SceneTree,
{
    fn rec_impl<N, T, F>(node: &N, target: &str, cast: &F) -> Option<T>
    where
        N: SceneTree,
        F: Fn(&N) -> Option<T>,
    {
        let mut index = 0;
        while index < node.child_count() {
            let child = node.child(index);
            if child.node_name() == target {
                if let Some(found) = cast(&child) {
                    return Some(found);
                }
            }
            if let Some(found) = rec_impl(&child, target, cast) {
                return Some(found);
            }
            index += 1;
        }
        None
    }
    rec_impl(node, target, &cast)
}

/// Collects all descendants of `node` that successfully cast to `T` in pre-order DFS.
///
/// `node` itself is excluded; matching parents appear before their matching descendants.
pub fn get_node_by_type_rec<N, T>(node: &N, cast: impl Fn(&N) -> Option<T>) -> Vec<T>
where
    N: SceneTree,
{
    fn rec_impl<N, T, F>(node: &N, cast: &F) -> Vec<T>
    where
        N: SceneTree,
        F: Fn(&N) -> Option<T>,
    {
        let mut out = Vec::new();
        let mut index = 0;
        while index < node.child_count() {
            let child = node.child(index);
            if let Some(found) = cast(&child) {
                out.push(found);
            }
            out.extend(rec_impl(&child, cast));
            index += 1;
        }
        out
    }
    rec_impl(node, &cast)
}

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
