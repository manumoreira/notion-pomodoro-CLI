"""Unit tests for Notion schema resolution and payload formatting."""

from unittest.mock import MagicMock
from notion_pomodoro.notion import NotionLogger


def test_resolve_property_mapping_user_schema():
    logger = NotionLogger(api_key="secret_test", database_id="db123")
    
    # User's exact schema + recommended tracking columns
    mock_properties = {
        "Task": {"type": "title"},
        "Status": {"type": "status"},
        "Project/client": {"type": "select"},
        "Deadline": {"type": "date"},
        "Parent item": {"type": "relation"},
        "Pomodoros": {"type": "number"},
        "Time Spent (min)": {"type": "number"},
    }

    mapping = logger._resolve_property_mapping(mock_properties)
    assert mapping["title"] == ("Task", "title")
    assert mapping["status"] == ("Status", "status")
    assert mapping["project_client"] == ("Project/client", "select")
    assert mapping["pomodoros"] == ("Pomodoros", "number")
    assert mapping["time_spent"] == ("Time Spent (min)", "number")
    # Deadline should NOT be used as session date
    assert mapping["session_date"] is None


def test_resolve_property_mapping_variations():
    logger = NotionLogger(api_key="secret_test", database_id="db123")
    
    mock_properties = {
        "Name": {"type": "title"},
        "Status": {"type": "select"},
        "Client": {"type": "multi_select"},
        "🍅": {"type": "number"},
        "Duration": {"type": "number"},
        "Date": {"type": "date"},
    }

    mapping = logger._resolve_property_mapping(mock_properties)
    assert mapping["title"] == ("Name", "title")
    assert mapping["status"] == ("Status", "select")
    assert mapping["project_client"] == ("Client", "multi_select")
    assert mapping["pomodoros"] == ("🍅", "number")
    assert mapping["time_spent"] == ("Duration", "number")
    assert mapping["session_date"] == ("Date", "date")


def test_resolve_property_mapping_pomodoro_tracking():
    logger = NotionLogger(api_key="secret_test", database_id="db123")
    
    mock_properties = {
        "Task": {"type": "title"},
        "pomodoro-tracking": {"type": "number"},
        "Time Spent (min)": {"type": "number"},
    }

    mapping = logger._resolve_property_mapping(mock_properties)
    assert mapping["pomodoros"] == ("pomodoro-tracking", "number")
    assert mapping["time_spent"] == ("Time Spent (min)", "number")


def test_record_or_increment_task_creates_new():
    logger = NotionLogger(api_key="secret_test", database_id="db123")
    
    mock_db = {
        "properties": {
            "Task": {"type": "title"},
            "Status": {"type": "status", "status": {"options": [{"name": "In Progress"}, {"name": "Done"}]}},
            "Project/client": {"type": "select"},
            "Pomodoros": {"type": "number"},
            "Time Spent (min)": {"type": "number"},
        }
    }
    logger.client.databases.retrieve = MagicMock(return_value=mock_db)
    logger.client.databases.query = MagicMock(return_value={"results": []})
    logger.client.pages.create = MagicMock(return_value={"id": "page-new-123", "url": "https://notion.so/page-new-123"})

    res = logger.record_or_increment_task(
        task_name="Implement Auth",
        duration_minutes=25,
        pomodoros_count=1,
        project_client="Acme Corp",
        mark_completed=False,
    )

    assert res["action"] == "created"
    assert res["id"] == "page-new-123"
    assert res["pomodoros"] == 1
    assert res["time_spent"] == 25
    
    logger.client.pages.create.assert_called_once()
    props = logger.client.pages.create.call_args[1]["properties"]
    assert props["Task"]["title"][0]["text"]["content"] == "Implement Auth"
    assert props["Pomodoros"]["number"] == 1
    assert props["Time Spent (min)"]["number"] == 25
    assert props["Project/client"]["select"]["name"] == "Acme Corp"
    assert props["Status"]["status"]["name"] == "In Progress"


def test_record_or_increment_task_updates_existing():
    logger = NotionLogger(api_key="secret_test", database_id="db123")
    
    mock_db = {
        "properties": {
            "Task": {"type": "title"},
            "Status": {"type": "status", "status": {"options": [{"name": "In Progress"}, {"name": "Done"}]}},
            "Pomodoros": {"type": "number"},
            "Time Spent (min)": {"type": "number"},
        }
    }
    mock_existing_page = {
        "id": "existing-page-456",
        "url": "https://notion.so/existing-page-456",
        "properties": {
            "Task": {"title": [{"plain_text": "Write Report"}]},
            "Pomodoros": {"number": 2},
            "Time Spent (min)": {"number": 50},
            "Status": {"status": {"name": "In Progress"}},
        }
    }
    logger.client.databases.retrieve = MagicMock(return_value=mock_db)
    logger.client.pages.retrieve = MagicMock(return_value=mock_existing_page)
    logger.client.pages.update = MagicMock(return_value=mock_existing_page)

    res = logger.record_or_increment_task(
        task_name="Write Report",
        page_id="existing-page-456",
        duration_minutes=25,
        pomodoros_count=1,
        mark_completed=True,
    )

    assert res["action"] == "updated"
    assert res["pomodoros"] == 3
    assert res["time_spent"] == 75
    
    logger.client.pages.update.assert_called_once()
    call_args = logger.client.pages.update.call_args[1]
    assert call_args["page_id"] == "existing-page-456"
    props = call_args["properties"]
    assert props["Pomodoros"]["number"] == 3
    assert props["Time Spent (min)"]["number"] == 75
    assert props["Status"]["status"]["name"] == "Done"



# --- Data-safety regression tests -------------------------------------------

import pytest
from notion_client.errors import APIResponseError, APIErrorCode
from notion_pomodoro.notion import NotionError

SCHEMA = {
    "properties": {
        "Task": {"type": "title"},
        "Status": {"type": "status", "status": {"options": [{"name": "In Progress"}, {"name": "Done"}]}},
        "Project/client": {"type": "multi_select"},
        "Pomodoros": {"type": "number"},
        "Time Spent (min)": {"type": "number"},
    }
}


def _page(page_id, title, poms=0, mins=0, projects=None):
    return {
        "id": page_id,
        "url": f"https://notion.so/{page_id}",
        "properties": {
            "Task": {"title": [{"plain_text": title}]},
            "Pomodoros": {"number": poms},
            "Time Spent (min)": {"number": mins},
            "Status": {"status": {"name": "In Progress"}},
            "Project/client": {"multi_select": [{"name": p} for p in (projects or [])]},
        },
    }


def _logger(query_results=None):
    logger = NotionLogger(api_key="secret_test", database_id="db123")
    logger.client = MagicMock()
    logger.client.databases.retrieve = MagicMock(return_value=SCHEMA)
    logger.client.databases.query = MagicMock(
        return_value={"results": query_results or [], "has_more": False}
    )
    logger.client.pages.create = MagicMock(return_value={"id": "new-page", "url": "https://notion.so/new-page"})
    logger.client.pages.update = MagicMock(side_effect=lambda page_id, properties: {"id": page_id, "url": "u"})
    return logger


def _api_error(code=APIErrorCode.RateLimited):
    import httpx
    return APIResponseError(code, 429, "rate limited", httpx.Headers(), "")


def test_find_task_ignores_partial_title_matches():
    """'Auth' must not match 'Refactor Auth flow' (issue #1)."""
    logger = _logger([_page("p1", "Refactor Auth flow")])
    assert logger.find_task_by_title("Auth") is None


def test_find_task_returns_real_title_for_case_insensitive_match():
    logger = _logger([_page("p1", "Refactor Auth flow"), _page("p2", "Write Report")])
    found = logger.find_task_by_title("  write report ")
    assert found["id"] == "p2"
    assert found["title"] == "Write Report"


def test_log_with_partial_name_creates_instead_of_hijacking_other_task():
    logger = _logger([_page("p1", "Refactor Auth flow", poms=4, mins=100)])
    res = logger.record_or_increment_task(task_name="Auth", duration_minutes=25)
    assert res["action"] == "created"
    logger.client.pages.update.assert_not_called()


def test_update_existing_task_never_rewrites_title():
    logger = _logger([_page("p2", "Write Report", poms=2, mins=50)])
    res = logger.record_or_increment_task(task_name="write report", duration_minutes=25)
    assert res["action"] == "updated"
    assert res["title"] == "Write Report"
    props = logger.client.pages.update.call_args[1]["properties"]
    assert "Task" not in props
    assert props["Pomodoros"]["number"] == 3


def test_update_existing_multi_select_merges_instead_of_overwriting():
    """Existing tags must be kept; a new tag is appended (issue #2)."""
    logger = _logger()
    logger.client.pages.retrieve = MagicMock(return_value=_page("p1", "T", projects=["Acme", "Internal"]))
    logger.record_or_increment_task(
        task_name="T", page_id="p1", duration_minutes=25, project_client="Backend"
    )
    props = logger.client.pages.update.call_args[1]["properties"]
    assert props["Project/client"]["multi_select"] == [
        {"name": "Acme"}, {"name": "Internal"}, {"name": "Backend"}
    ]


def test_update_existing_multi_select_untouched_when_tag_already_present():
    logger = _logger()
    logger.client.pages.retrieve = MagicMock(return_value=_page("p1", "T", projects=["Acme", "Internal"]))
    logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25, project_client="acme")
    props = logger.client.pages.update.call_args[1]["properties"]
    assert "Project/client" not in props


def test_update_existing_select_is_not_overwritten():
    schema = {"properties": dict(SCHEMA["properties"], **{"Project/client": {"type": "select"}})}
    logger = _logger()
    logger.client.databases.retrieve = MagicMock(return_value=schema)
    page = _page("p1", "T")
    page["properties"]["Project/client"] = {"select": {"name": "Acme"}}
    logger.client.pages.retrieve = MagicMock(return_value=page)
    logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25, project_client="Other")
    props = logger.client.pages.update.call_args[1]["properties"]
    assert "Project/client" not in props


def test_page_retrieve_failure_raises_instead_of_creating_duplicate():
    """A transient error must never be treated as 'task does not exist' (issue #3)."""
    logger = _logger()
    logger.client.pages.retrieve = MagicMock(side_effect=_api_error())
    with pytest.raises(NotionError):
        logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25)
    logger.client.pages.create.assert_not_called()


def test_search_failure_raises_instead_of_creating_duplicate():
    logger = _logger()
    logger.client.databases.query = MagicMock(side_effect=_api_error())
    with pytest.raises(NotionError):
        logger.record_or_increment_task(task_name="T", duration_minutes=25)
    logger.client.pages.create.assert_not_called()


def test_fetch_recent_tasks_raises_on_api_error():
    logger = _logger()
    logger.client.databases.query = MagicMock(side_effect=_api_error())
    with pytest.raises(NotionError):
        logger.fetch_recent_tasks()


def test_find_task_paginates_until_exact_match():
    logger = _logger()
    logger.client.databases.query = MagicMock(side_effect=[
        {"results": [_page("p1", "Report draft")], "has_more": True, "next_cursor": "c2"},
        {"results": [_page("p2", "Report")], "has_more": False},
    ])
    assert logger.find_task_by_title("report")["id"] == "p2"
    assert logger.client.databases.query.call_args_list[1][1]["start_cursor"] == "c2"


# --- Status selection (issue #5) --------------------------------------------

def _status_schema(options, groups=None):
    schema = {"properties": dict(SCHEMA["properties"])}
    schema["properties"]["Status"] = {
        "type": "status",
        "status": {
            "options": [{"id": f"id-{n}", "name": n} for n in options],
            "groups": [
                {"name": g, "option_ids": [f"id-{n}" for n in names]}
                for g, names in (groups or {}).items()
            ],
        },
    }
    return schema


def _status_logger(options, groups=None, current_status="Not started"):
    logger = _logger()
    logger.client.databases.retrieve = MagicMock(return_value=_status_schema(options, groups))
    page = _page("p1", "T")
    page["properties"]["Status"] = {"status": {"name": current_status}}
    logger.client.pages.retrieve = MagicMock(return_value=page)
    return logger


def _written_status(logger):
    return logger.client.pages.update.call_args[1]["properties"].get("Status")


DEFAULT_STATUS = ["Not started", "In progress", "Blocked", "Done"]
DEFAULT_GROUPS = {"To-do": ["Not started"], "In progress": ["In progress", "Blocked"], "Complete": ["Done"]}


def test_explicit_status_is_used_even_when_listed_after_an_alias():
    logger = _status_logger(DEFAULT_STATUS, DEFAULT_GROUPS)
    res = logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25, status="blocked")
    assert _written_status(logger) == {"status": {"name": "Blocked"}}
    assert res["status"] == "Blocked"


def test_unknown_explicit_status_raises_with_valid_options():
    logger = _status_logger(DEFAULT_STATUS, DEFAULT_GROUPS)
    with pytest.raises(NotionError, match="'Blocked'"):
        logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25, status="Waiting")
    logger.client.pages.update.assert_not_called()


def test_pomodoro_moves_not_started_task_to_in_progress():
    logger = _status_logger(DEFAULT_STATUS, DEFAULT_GROUPS, current_status="Not started")
    logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25)
    assert _written_status(logger) == {"status": {"name": "In progress"}}


@pytest.mark.parametrize("current", ["Done", "Blocked"])
def test_pomodoro_does_not_reopen_done_or_move_blocked_task(current):
    logger = _status_logger(DEFAULT_STATUS, DEFAULT_GROUPS, current_status=current)
    res = logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25)
    assert _written_status(logger) is None
    assert res["status"] is None


def test_custom_status_names_resolved_through_notion_groups():
    options = ["Backlog", "Working on it", "Shipped"]
    groups = {"To-do": ["Backlog"], "In progress": ["Working on it"], "Complete": ["Shipped"]}
    logger = _status_logger(options, groups, current_status="Backlog")
    logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25)
    assert _written_status(logger) == {"status": {"name": "Working on it"}}

    logger = _status_logger(options, groups, current_status="Working on it")
    logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25, mark_completed=True)
    assert _written_status(logger) == {"status": {"name": "Shipped"}}


def test_status_left_alone_when_no_suitable_option_instead_of_failing():
    logger = _status_logger(["Idea", "Someday"], current_status="Idea")
    res = logger.record_or_increment_task(task_name="T", page_id="p1", duration_minutes=25, mark_completed=True)
    assert _written_status(logger) is None
    assert res["action"] == "updated"
