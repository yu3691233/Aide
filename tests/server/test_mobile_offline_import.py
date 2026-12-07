"""Offline imports use only temporary storage, without starting bridge services."""
import json
import sys
import threading
import types
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'server'))
import config
import task_runtime
from routes.mobile_routes import mobile_bp


@pytest.fixture
def setup(tmp_path, monkeypatch):
    project = tmp_path / 'original'; project.mkdir()
    other = tmp_path / 'current'; other.mkdir()
    settings = {'projects': [{'path': str(project)}, {'path': str(other)}],
                'current_project': str(other), 'project_dir': str(other)}
    monkeypatch.setattr(config, 'load_settings', lambda: dict(settings))
    runtime = object.__new__(task_runtime.TaskRuntime)
    runtime.state_dir = str(tmp_path / 'state'); Path(runtime.state_dir).mkdir()
    runtime._lock = threading.RLock()
    monkeypatch.setattr(task_runtime, '_detect_git_version', lambda: '')
    monkeypatch.setattr(task_runtime, '_detect_app_version', lambda: '')
    publish = Mock(); monkeypatch.setattr(task_runtime.bus, 'publish', publish)
    monkeypatch.setitem(sys.modules, 'shared_runtime', types.SimpleNamespace(runtime=runtime))
    app = Flask(__name__); app.register_blueprint(mobile_bp)
    payload = {'project': str(project), 'text': '离线任务', 'preferred_target_ide': 'codex', 'client_request_id': str(uuid.uuid4())}
    return app, runtime, payload, settings, publish


def test_retry_returns_one_unassigned_draft_in_original_project(setup):
    app, runtime, payload, settings, publish = setup
    client = app.test_client()
    first = client.post('/api/mobile/offline-tasks/import', json=payload)
    second = client.post('/api/mobile/offline-tasks/import', json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json == second.json
    tasks = json.loads(Path(runtime._tasks_file_for_project(payload['project'])).read_text('utf-8'))
    assert len(tasks) == 1
    task = tasks[0]
    assert task['project'] == payload['project'] != settings['current_project']
    assert task['status'] == 'draft' and task['target_ide'] is None
    assert task['metadata']['preferred_target_ide'] == 'codex'
    assert publish.call_count == 1 and publish.call_args.args[0] == 'task.created'
    assert first.headers['Cache-Control'] == 'no-store'


def test_changed_payload_rejected_even_after_task_edit(setup):
    app, runtime, payload, _, _ = setup
    client = app.test_client()
    assert client.post('/api/mobile/offline-tasks/import', json=payload).status_code == 200
    location = Path(runtime._tasks_file_for_project(payload['project']))
    tasks = json.loads(location.read_text('utf-8')); tasks[0]['text'] = '后来在电脑编辑'
    task_runtime.safe_write_json(str(location), tasks)
    assert client.post('/api/mobile/offline-tasks/import', json=payload).status_code == 200
    assert client.post('/api/mobile/offline-tasks/import', json={**payload, 'text': '不同内容'}).status_code == 409
    assert len(json.loads(location.read_text('utf-8'))) == 1


def test_parallel_retries_do_not_duplicate_or_overwrite_other_imports(setup):
    app, runtime, payload, _, _ = setup
    second = {**payload, 'client_request_id': str(uuid.uuid4()), 'text': '另一条任务'}
    def submit(body):
        with app.test_client() as client:
            return client.post('/api/mobile/offline-tasks/import', json=body).status_code
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(submit, [payload, second] * 6)) == [200] * 12
    tasks = json.loads(Path(runtime._tasks_file_for_project(payload['project'])).read_text('utf-8'))
    assert len(tasks) == 2 and len({task['task_id'] for task in tasks}) == 2


@pytest.mark.parametrize('override', [{'project': 'unknown'}, {'text': ''}, {'text': 42}, {'client_request_id': 'bad'}, {'preferred_target_ide': []}])
def test_invalid_or_removed_project_preserves_storage(setup, override):
    app, runtime, payload, _, publish = setup
    response = app.test_client().post('/api/mobile/offline-tasks/import', json={**payload, **override})
    assert response.status_code in (400, 409)
    assert list(Path(runtime.state_dir).iterdir()) == []
    publish.assert_not_called()


def test_storage_failure_does_not_claim_success_or_publish(setup, monkeypatch):
    app, runtime, payload, _, publish = setup
    runtime._tasks_file_for_project(payload['project'])
    monkeypatch.setattr(task_runtime, 'safe_write_json', lambda *args, **kwargs: False)
    response = app.test_client().post('/api/mobile/offline-tasks/import', json=payload)
    assert response.status_code == 503
    publish.assert_not_called()


def test_corrupt_storage_is_preserved(setup):
    app, runtime, payload, _, publish = setup
    location = Path(runtime._tasks_file_for_project(payload['project']))
    location.write_text('broken existing task data', encoding='utf-8')
    assert app.test_client().post('/api/mobile/offline-tasks/import', json=payload).status_code == 503
    assert location.read_text('utf-8') == 'broken existing task data'
    publish.assert_not_called()
