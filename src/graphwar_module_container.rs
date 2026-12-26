//! Type-erased module registry (`GraphwarModuleContainer`) storing shared
//! `Rc<RefCell<M>>` game managers keyed by `TypeId`.
//!
//! Both client and embedded server containers own their manager singletons through
//! this table while managers hold a `Weak<RefCell<Self>>` back-reference for
//! cross-manager lookups without forming strong reference cycles.
//!
//! Managers are registered once during container initialization and queried by concrete type.
//! Lookups downcast the type-erased `Rc<dyn Any>` handle back to `Rc<RefCell<M>>`.

use std::any::{Any, TypeId};
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_module_container::*;

/// Type-erased registry mapping each manager type `M` to its shared `Rc<RefCell<M>>`.
#[derive(Default)]
pub struct GraphwarModuleContainer {
    /// Registered manager instances indexed by concrete `TypeId`.
    modules: HashMap<TypeId, Rc<dyn Any>>,
}

impl GraphwarModuleContainer {
    /// Creates an empty module container.
    pub fn new() -> Self {
        Self {
            modules: HashMap::new(),
        }
    }

    /// Registers `module` under `TypeId::of::<M>()`, replacing and dropping any previous instance.
    pub fn add_module<M: 'static>(&mut self, module: Rc<RefCell<M>>) {
        // Keep the incoming handle alive until the replaced entry is dropped.
        self.modules.insert(TypeId::of::<M>(), module.clone());
    }

    /// Looks up the registered manager of type `M` and returns a cloned strong reference.
    pub fn get_module<M: 'static>(&self) -> Option<Rc<RefCell<M>>> {
        let any: &Rc<dyn Any> = self.modules.get(&TypeId::of::<M>())?;
        Rc::clone(any).downcast::<RefCell<M>>().ok()
    }

    /// Upgrades a weak container handle, borrows the container immutably, and looks up `M`.
    pub fn get_module_wk<M: 'static>(container: &Weak<RefCell<Self>>) -> Option<Rc<RefCell<M>>> {
        let this = container.upgrade()?;
        let guard = this.borrow();
        guard.get_module::<M>()
    }

    /// Returns the number of registered modules.
    pub fn len(&self) -> usize {
        self.modules.len()
    }

    /// Returns whether no modules are registered.
    pub fn is_empty(&self) -> bool {
        self.modules.is_empty()
    }

    /// Returns whether a module of type `M` is registered.
    pub fn contains<M: 'static>(&self) -> bool {
        self.modules.contains_key(&TypeId::of::<M>())
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_module_container__smoke.rs"]
mod smoke;
