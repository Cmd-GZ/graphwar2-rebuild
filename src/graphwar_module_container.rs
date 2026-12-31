//! Client and room managers, keyed by their concrete type.

use std::any::{Any, TypeId};
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};

#[derive(Default)]
pub struct GraphwarModuleContainer {
    modules: HashMap<TypeId, Rc<dyn Any>>,
}

impl GraphwarModuleContainer {
    pub fn new() -> Self {
        Self { modules: HashMap::new() }
    }

    pub fn add_module<M: 'static>(&mut self, module: Rc<RefCell<M>>) {
        // Retain the input until the replaced instance has been dropped.
        self.modules.insert(TypeId::of::<M>(), module.clone());
    }

    pub fn get_module<M: 'static>(&self) -> Option<Rc<RefCell<M>>> {
        let module = self.modules.get(&TypeId::of::<M>())?;
        module.clone().downcast::<RefCell<M>>().ok()
    }

    pub fn get_module_wk<M: 'static>(container: &Weak<RefCell<Self>>) -> Option<Rc<RefCell<M>>> {
        let parent = container.upgrade()?;
        let guard = parent.borrow();
        let module = guard.modules.get(&TypeId::of::<M>())?;
        module.clone().downcast::<RefCell<M>>().ok()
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
