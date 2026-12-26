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
