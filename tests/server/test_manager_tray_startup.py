from unittest.mock import patch

import manager_tray


class _FakeIcon:
    def __init__(self, *, name, icon, title, menu):
        self.name = name
        self.icon = icon
        self.title = title
        self.menu = menu
        self.visible = False

    def run(self, setup=None):
        assert setup is not None
        setup(self)


def test_run_manager_shows_tray_before_starting_service():
    events = []
    fake_icon = _FakeIcon(
        name="AideLinkManager", icon=object(), title="", menu=object()
    )

    def mark_visible_before_service_check():
        events.append(("service_check", fake_icon.visible))
        return False

    def mark_service_start():
        events.append(("service_start", fake_icon.visible))
        return True, "started"

    with patch.object(manager_tray, "acquire_tray_single_instance", return_value=True), \
            patch.object(manager_tray, "write_pid_file"), \
            patch.object(manager_tray.atexit, "register"), \
            patch.object(manager_tray, "create_tray_icon", return_value=object()), \
            patch.object(manager_tray, "Icon", return_value=fake_icon), \
            patch.object(manager_tray, "is_flask_running", side_effect=mark_visible_before_service_check), \
            patch.object(manager_tray, "start_flask_service", side_effect=mark_service_start), \
            patch.object(manager_tray, "load_config", return_value={}), \
            patch.object(manager_tray, "refresh_tray_menu") as refresh, \
            patch.object(manager_tray.threading.Thread, "start"):
        manager_tray.run_manager()

    assert events == [("service_check", True), ("service_start", True)]
    refresh.assert_called_once_with()


def test_starting_menu_does_not_probe_service_or_devices():
    with patch.object(manager_tray, "get_service_status") as service_status, \
            patch.object(manager_tray, "get_device_list") as devices, \
            patch.object(manager_tray, "get_adb_devices") as adb_devices:
        menu = manager_tray.build_starting_tray_menu()

    assert menu is not None
    service_status.assert_not_called()
    devices.assert_not_called()
    adb_devices.assert_not_called()
