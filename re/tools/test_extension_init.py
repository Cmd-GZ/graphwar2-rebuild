"""Reject mislabeled or ambiguous inlined extension lifecycle events."""

from unittest import TestCase
from unittest.mock import Mock, patch

from extension_init import observe_deinit, observe_worker


def guest():
    wrapper = "godot_core::private::handle_panic::<godot_core::init::"
    vm = Mock()
    vm.symbols = [(100, "stage"), (200, "after_stage")]
    for pc, name in [(300, "ffi_deinitialize_layer"), (400, "shutdown_func")]:
        vm.symbols.append(
            (pc, f"{wrapper}{name}<gw2_rebuild::GraphwarExtension>::wrapped")
        )
    vm.one.return_value = 500
    vm.pick.return_value = 100
    return vm


class LifecycleHooks(TestCase):
    def test_only_registry_acquisition_in_the_selected_stage(self):
        vm, event = guest(), Mock()
        observe_worker(vm, "start", event)
        hook = vm.uc.hook_add.call_args.args[1]

        def access(pc, addr=500, width=4, new=1, old=0, code=b"\xf0\x0f\xb1"):
            vm.uc.reg_read.return_value = pc
            vm.rd.return_value = code
            vm.u32.return_value = old
            hook(vm.uc, None, addr, width, new, None)

        access(150)
        access(99)
        access(200)
        access(150, new=0)
        for invalid in (
            dict(addr=501),
            dict(width=1),
            dict(old=2),
            dict(code=b"\x0f\xb1\x00"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(AssertionError):
                access(150, **invalid)
        event.assert_called_once_with(vm.uc)

    def test_restore_uses_the_actual_return_address(self):
        vm, stages = guest(), []
        with patch(
            "campaign_dispatch.calls",
            side_effect=[[(310, 315, 500)], [(410, 415, 500)]],
        ):
            self.assertTrue(observe_deinit(vm, stages.append))
        hook = vm.uc.hook_add.call_args.args[1]
        for address in (415, 315):
            vm.rq.return_value = address
            hook(vm.uc)
        self.assertEqual(stages, [4, 2])
        vm.rq.return_value = 416
        with self.assertRaises(KeyError):
            hook(vm.uc)

    def test_restore_requires_two_unambiguous_callers(self):
        for second in (
            [],
            [(410, 415, 600)],
            [(310, 315, 500)],
            [(410, 415, 500), (430, 435, 500)],
        ):
            vm = guest()
            with (
                self.subTest(second=second),
                patch(
                    "campaign_dispatch.calls", side_effect=[[(310, 315, 500)], second]
                ),
                self.assertRaises(AssertionError),
            ):
                observe_deinit(vm, Mock())
            vm.uc.hook_add.assert_not_called()
