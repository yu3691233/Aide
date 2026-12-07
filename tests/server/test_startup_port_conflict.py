from unittest.mock import Mock

import start_services


def test_conflicting_port_reports_failure_without_launching_background_services(monkeypatch):
    stop = Mock()
    launch = Mock()
    notify = Mock()
    monkeypatch.setattr(start_services, 'kill_existing_processes', stop)
    monkeypatch.setattr(start_services, 'check_bridge_port', Mock(side_effect=OSError('address in use')))
    monkeypatch.setattr(start_services, 'show_startup_error', notify)
    monkeypatch.setattr(start_services.subprocess, 'Popen', launch)
    assert start_services.start_services() == 1
    stop.assert_called_once_with()
    notify.assert_called_once()
    launch.assert_not_called()


def test_preflight_respects_config_and_environment_without_contacting_service(monkeypatch):
    fake_socket = Mock()
    fake_socket.__enter__ = Mock(return_value=fake_socket)
    fake_socket.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(start_services, 'load_config', lambda: {'flask_host': '127.0.0.1', 'flask_port': 5100})
    monkeypatch.setenv('AIDELINK_FLASK_SERVICE_PORT', '5200')
    monkeypatch.delenv('AIDELINK_FLASK_SERVICE_HOST', raising=False)
    monkeypatch.setattr(start_services.socket, 'socket', Mock(return_value=fake_socket))
    start_services.check_bridge_port()
    fake_socket.bind.assert_called_once_with(('127.0.0.1', 5200))
