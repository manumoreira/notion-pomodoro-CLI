"""Notion API client integration for validating databases and logging Pomodoro sessions."""

import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, Optional, Tuple
from notion_client import Client
from notion_client.errors import APIResponseError, RequestTimeoutError

# Upper bound on result pages scanned when searching for a task by title (100 rows each).
_MAX_SEARCH_PAGES = 10


class NotionError(Exception):
    """Custom exception for Notion API operations."""
    pass


@contextmanager
def _notion_errors(action: str) -> Iterator[None]:
    """Re-raise any failure inside the block as a NotionError describing `action`."""
    try:
        yield
    except NotionError:
        raise
    except APIResponseError as err:
        raise NotionError(f"Could not {action}: {err} ({_code(err)})") from err
    except RequestTimeoutError as err:
        raise NotionError(f"Could not {action}: request timed out") from err
    except Exception as err:
        raise NotionError(f"Could not {action}: {err}") from err


_DONE_ALIASES = ["done", "completed", "complete", "finished"]
_IN_PROGRESS_ALIASES = ["in progress", "in-progress", "doing", "active", "started"]
_NOT_STARTED_ALIASES = ["not started", "to do", "to-do", "todo", "backlog", "new"]
# Names of Notion's built-in status groups.
_DONE_GROUPS = ["complete", "completed", "done"]
_IN_PROGRESS_GROUPS = ["in progress"]
_NOT_STARTED_GROUPS = ["to-do", "to do", "todo", "not started"]


def _choose_status(
    prop_name: str,
    prop_type: str,
    schema_prop: Dict[str, Any],
    requested: Optional[str],
    mark_completed: bool,
    current_status: Optional[str],
) -> Optional[str]:
    """
    Decide which status option to write, or None to leave the status unchanged.

    - An explicitly requested status must exist (case-insensitive); otherwise NotionError
      lists the valid options instead of silently writing something else.
    - Marking complete picks a "done"-like option, falling back to Notion's Complete group.
    - Otherwise the task moves to an "in progress"-like option only if it is new or not
      started yet, so Done / Blocked / In Review tasks are not reopened by a pomodoro.
    - Options are never invented: if nothing suitable exists the status is left alone.
    """
    config = schema_prop.get(prop_type) or {}
    options = [o for o in config.get("options", []) if o.get("name")]
    groups = config.get("groups", []) if prop_type == "status" else []

    def by_name(name: str) -> Optional[str]:
        wanted = name.strip().casefold()
        return next((o["name"] for o in options if o["name"].casefold() == wanted), None)

    def by_alias(aliases: list) -> Optional[str]:
        return next((m for a in aliases if (m := by_name(a))), None)

    def by_group(group_names: list) -> Optional[str]:
        names_by_id = {o.get("id"): o["name"] for o in options}
        for group in groups:
            if group.get("name", "").casefold() in group_names:
                for option_id in group.get("option_ids", []):
                    if option_id in names_by_id:
                        return names_by_id[option_id]
        return None

    def in_group(option_name: str, group_names: list) -> bool:
        option_ids = {o.get("id") for o in options if o["name"].casefold() == option_name.casefold()}
        return any(
            group.get("name", "").casefold() in group_names and option_ids & set(group.get("option_ids", []))
            for group in groups
        )

    if requested:
        match = by_name(requested)
        if match:
            return match
        valid = ", ".join(f"'{o['name']}'" for o in options) or "none"
        raise NotionError(f"Status '{requested}' is not an option of the '{prop_name}' column. Valid options: {valid}.")

    if mark_completed:
        return by_alias(_DONE_ALIASES) or by_group(_DONE_GROUPS)

    if current_status:
        not_started = (
            current_status.casefold() in _NOT_STARTED_ALIASES
            or in_group(current_status, _NOT_STARTED_GROUPS)
        )
        if not not_started:
            return None
    return by_alias(_IN_PROGRESS_ALIASES) or by_group(_IN_PROGRESS_GROUPS)


def _code(err: APIResponseError) -> str:
    """Notion error code as plain text ('rate_limited', not 'APIErrorCode.RateLimited')."""
    return str(getattr(err.code, "value", err.code))


def _normalize_title(title: str) -> str:
    """Normalize a task title for comparison: collapse whitespace, ignore case."""
    return " ".join(title.split()).casefold()


class NotionLogger:
    """Handles communication with the Notion API to manage and update tasks & Pomodoro sessions."""

    def __init__(self, api_key: str, database_id: str):
        self.api_key = api_key
        self.database_id = database_id
        # notion_client logs every failed request at WARNING to stderr; the CLI reports
        # errors itself, so only let through errors from the library.
        self.client = Client(auth=api_key, log_level=logging.ERROR)

    def _get_db_info(self) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[str]]:
        """
        Retrieve database object, properties dictionary, and primary data_source_id.
        Handles both traditional database schemas and Notion API 2025+ data_sources schemas.
        """
        db = self.client.databases.retrieve(database_id=self.database_id)
        properties = db.get("properties") or {}
        data_source_id = None

        data_sources = db.get("data_sources", [])
        if data_sources:
            data_source_id = data_sources[0].get("id")
            if not properties and hasattr(self.client, "data_sources") and data_source_id:
                try:
                    ds = self.client.data_sources.retrieve(data_source_id=data_source_id)
                    properties = ds.get("properties") or {}
                except Exception:
                    pass

        return db, properties, data_source_id

    def _query_database(self, data_source_id: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        """
        Query database records supporting both client.data_sources.query and client.databases.query.
        """
        if data_source_id and hasattr(self.client, "data_sources"):
            return self.client.data_sources.query(data_source_id=data_source_id, **kwargs)
        if hasattr(self.client.databases, "query"):
            return self.client.databases.query(database_id=self.database_id, **kwargs)
        if hasattr(self.client, "data_sources"):
            _, _, ds_id = self._get_db_info()
            if ds_id:
                return self.client.data_sources.query(data_source_id=ds_id, **kwargs)
        raise NotionError("Could not query Notion database: no supported query method found.")

    def validate_connection(self) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Validate authentication and database access.
        
        Returns:
            (is_valid: bool, message: str, db_metadata: dict)
        """
        try:
            # 1. Check API token validity
            user = self.client.users.me()
            bot_name = user.get("name", "Notion Integration")

            # 2. Check Database access
            db, properties, data_source_id = self._get_db_info()
            
            # Extract database title
            title_list = db.get("title", [])
            db_title = "".join([t.get("plain_text", "") for t in title_list]) or "Untitled Database"
            
            schema_summary = {
                name: prop.get("type") for name, prop in properties.items()
            }

            return True, f"Successfully connected to '{db_title}' via bot '{bot_name}'", {
                "title": db_title,
                "bot_name": bot_name,
                "properties": schema_summary,
                "raw_properties": properties,
                "data_source_id": data_source_id
            }

        except APIResponseError as err:
            if err.code == "unauthorized":
                return False, "Invalid Notion API key (Unauthorized 401). Please check your NOTION_API_KEY.", {}
            elif err.code == "object_not_found":
                return (
                    False,
                    "Database not found (404). Please verify NOTION_DATABASE_ID and ensure your "
                    "Notion Integration has been shared with the database:\n"
                    "  1. Open your database in Notion.\n"
                    "  2. Click the '...' menu at the top right.\n"
                    "  3. Click 'Connections' -> Add your integration.",
                    {}
                )
            elif err.code == "rate_limited":
                return False, "Notion API rate limit exceeded. Please try again in a few moments.", {}
            else:
                return False, f"Notion API error: {err} (code: {_code(err)})", {}

        except RequestTimeoutError:
            return False, "Notion API request timed out. Please check your network connection.", {}
        except Exception as e:
            return False, f"Unexpected error connecting to Notion: {str(e)}", {}

    def _resolve_property_mapping(self, db_properties: Dict[str, Any]) -> Dict[str, Optional[Tuple[str, str]]]:
        """
        Intelligently map logical fields (title, status, project_client, pomodoros, time_spent, session_date)
        to actual properties in the user's Notion database.
        """
        mapping: Dict[str, Optional[Tuple[str, str]]] = {
            "title": None,
            "status": None,
            "project_client": None,
            "pomodoros": None,
            "time_spent": None,
            "session_date": None,
        }

        # 1. Title property (required by Notion on all databases)
        for name, prop in db_properties.items():
            if prop.get("type") == "title":
                mapping["title"] = (name, "title")
                break

        # 2. Status property (status or select)
        for name, prop in db_properties.items():
            p_type = prop.get("type")
            if p_type in ["status", "select"]:
                if name.lower() in ["status", "state"]:
                    mapping["status"] = (name, p_type)
                    break
                elif mapping["status"] is None and p_type == "status":
                    mapping["status"] = (name, p_type)

        # 3. Project / Client property (select, multi_select, rich_text, relation)
        project_candidates = ["project/client", "project / client", "project", "client", "tags", "tag", "category"]
        for name, prop in db_properties.items():
            p_type = prop.get("type")
            if p_type in ["select", "multi_select", "relation", "rich_text"]:
                if name.lower() in project_candidates:
                    mapping["project_client"] = (name, p_type)
                    if "project" in name.lower() or "client" in name.lower():
                        break
                elif mapping["project_client"] is None and name != (mapping["status"][0] if mapping["status"] else None):
                    mapping["project_client"] = (name, p_type)

        # 4. Pomodoros counter (number)
        pomo_candidates = [
            "pomodoros", "pomodoro", "pomodoro-tracking", "pomodoro tracking",
            "pomodoro_tracking", "pomodoro count", "🍅", "cycles", "poms"
        ]
        for name, prop in db_properties.items():
            if prop.get("type") == "number":
                if name.lower() in pomo_candidates or "pomodoro" in name.lower() or "🍅" in name:
                    mapping["pomodoros"] = (name, "number")
                    break

        # 5. Time Spent / Duration (number)
        duration_candidates = [
            "time spent (min)", "time spent (mins)", "time spent", "duration (min)",
            "duration (mins)", "duration", "minutes", "min", "time tracked", "time", "focus time"
        ]
        for name, prop in db_properties.items():
            if prop.get("type") == "number":
                # Ensure we don't accidentally assign the same column as Pomodoros
                if mapping["pomodoros"] and name == mapping["pomodoros"][0]:
                    continue
                if name.lower() in duration_candidates or "time spent" in name.lower():
                    mapping["time_spent"] = (name, "number")
                    break
                elif mapping["time_spent"] is None and not mapping["pomodoros"]:
                    mapping["time_spent"] = (name, "number")

        # 6. Session Date (date - excluding Deadline/Due Date)
        date_candidates = ["date", "last worked", "completed at", "timestamp", "logged at"]
        for name, prop in db_properties.items():
            if prop.get("type") == "date":
                if "deadline" in name.lower() or "due" in name.lower():
                    # Preserve deadline - do not map as session date
                    continue
                if name.lower() in date_candidates or mapping["session_date"] is None:
                    mapping["session_date"] = (name, "date")
                    if name.lower() in ["date", "last worked", "completed at"]:
                        break

        return mapping

    # ------------------------------------------------------------------
    # Page helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _title_prop_name(mapping: Dict[str, Optional[Tuple[str, str]]]) -> str:
        if not mapping.get("title"):
            raise NotionError("The Notion database has no title property.")
        return mapping["title"][0]

    @staticmethod
    def _page_to_task(page: Dict[str, Any], mapping: Dict[str, Optional[Tuple[str, str]]]) -> Dict[str, Any]:
        """Extract the CLI's view of a task from a raw Notion page."""
        props = page.get("properties", {})

        title = ""
        if mapping.get("title"):
            title_objs = props.get(mapping["title"][0], {}).get("title", [])
            title = "".join(t.get("plain_text", "") for t in title_objs).strip()

        status_val = ""
        if mapping.get("status"):
            s_name, s_type = mapping["status"]
            s_obj = props.get(s_name, {}).get(s_type) or {}
            status_val = s_obj.get("name", "")

        project_val = ""
        if mapping.get("project_client"):
            p_name, p_type = mapping["project_client"]
            p_obj = props.get(p_name, {})
            if p_type == "select" and p_obj.get("select"):
                project_val = p_obj["select"].get("name", "")
            elif p_type == "multi_select" and p_obj.get("multi_select"):
                project_val = ", ".join(m.get("name", "") for m in p_obj["multi_select"])
            elif p_type == "rich_text" and p_obj.get("rich_text"):
                project_val = "".join(t.get("plain_text", "") for t in p_obj["rich_text"])

        def _number(role: str) -> int:
            if not mapping.get(role):
                return 0
            return props.get(mapping[role][0], {}).get("number") or 0

        page_id = page.get("id", "")
        return {
            "id": page_id,
            "title": title,
            "status": status_val,
            "project": project_val,
            "pomodoros": _number("pomodoros"),
            "time_spent": _number("time_spent"),
            "url": page.get("url") or f"https://notion.so/{page_id.replace('-', '')}",
            "raw_page": page,
        }

    @staticmethod
    def _project_payload(
        prop_type: str,
        value: str,
        existing_prop: Optional[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """
        Build the property payload for the project/client column, or None to leave it alone.

        For new pages (existing_prop is None) the value is set. For existing pages we never
        clobber data: multi_select values are merged, select / rich_text are only filled when empty.
        """
        value = value.strip()
        if not value:
            return None

        if prop_type == "multi_select":
            current = [{"name": m["name"]} for m in (existing_prop or {}).get("multi_select") or [] if m.get("name")]
            if any(m["name"].casefold() == value.casefold() for m in current):
                return None
            return {"multi_select": current + [{"name": value}]}

        if existing_prop is not None and existing_prop.get(prop_type):
            # select / rich_text already holds a value: preserve it.
            return None
        if prop_type == "select":
            return {"select": {"name": value}}
        if prop_type == "rich_text":
            return {"rich_text": [{"type": "text", "text": {"content": value}}]}
        return None  # relation etc. cannot be set from free text

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def fetch_recent_tasks(self, limit: int = 15) -> list[Dict[str, Any]]:
        """
        Fetch recently edited tasks from the Notion database.

        Returns a list of dicts: [{'id', 'title', 'status', 'project', 'pomodoros', 'time_spent', 'url', 'raw_page'}].
        Raises NotionError if Notion cannot be reached or queried.
        """
        with _notion_errors("fetch tasks from Notion"):
            _, properties, data_source_id = self._get_db_info()
            mapping = self._resolve_property_mapping(properties)
            self._title_prop_name(mapping)

            response = self._query_database(
                data_source_id=data_source_id,
                page_size=limit,
                sorts=[{"timestamp": "last_edited_time", "direction": "descending"}],
            )

        tasks = [self._page_to_task(page, mapping) for page in response.get("results", [])]
        return [t for t in tasks if t["title"]]

    def find_task_by_title(self, task_title: str) -> Optional[Dict[str, Any]]:
        """
        Find a task whose title equals task_title (case- and whitespace-insensitive).

        Only exact title matches are returned: 'Auth' never matches 'Refactor Auth flow'.
        If several pages share the title, the most recently edited one wins.
        Returns None if no such task exists; raises NotionError if Notion cannot be queried.
        """
        wanted = _normalize_title(task_title)
        if not wanted:
            return None

        with _notion_errors("search Notion for the task"):
            _, properties, data_source_id = self._get_db_info()
            mapping = self._resolve_property_mapping(properties)
            title_prop_name = self._title_prop_name(mapping)

            # Notion's title filters are case-sensitive for `equals`, so query with
            # `contains` and compare exact (normalized) titles locally.
            cursor: Optional[str] = None
            for _ in range(_MAX_SEARCH_PAGES):
                query: Dict[str, Any] = {
                    "filter": {"property": title_prop_name, "title": {"contains": task_title.strip()}},
                    "sorts": [{"timestamp": "last_edited_time", "direction": "descending"}],
                    "page_size": 100,
                }
                if cursor:
                    query["start_cursor"] = cursor
                response = self._query_database(data_source_id=data_source_id, **query)

                for page in response.get("results", []):
                    task = self._page_to_task(page, mapping)
                    if _normalize_title(task["title"]) == wanted:
                        return task

                if not response.get("has_more") or not response.get("next_cursor"):
                    break
                cursor = response["next_cursor"]

        return None

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------

    def record_or_increment_task(
        self,
        task_name: str,
        duration_minutes: int,
        pomodoros_count: int = 1,
        page_id: Optional[str] = None,
        project_client: Optional[str] = None,
        status: Optional[str] = None,
        mark_completed: bool = False,
        completed_at: Optional[datetime] = None
    ) -> Dict[str, Any]:
        """
        Record or increment task progress in Notion.

        The task is identified by page_id or, failing that, by an exact title match.
        If it exists:
          - Increments 'Pomodoros' and adds to 'Time Spent (min)'
          - Updates Status and Session Date if available
          - Never renames the page; never overwrites an existing project/client value
            (multi_select values are merged, select/text values only filled when empty)
        Otherwise a new page is created.

        Raises NotionError on any failure. In particular, a failed lookup is never
        treated as "task does not exist", so a transient error cannot create duplicates.
        """
        now = completed_at or datetime.now(timezone.utc)

        with _notion_errors("read the Notion database schema"):
            _, properties_schema, data_source_id = self._get_db_info()
        mapping = self._resolve_property_mapping(properties_schema)

        existing_task: Optional[Dict[str, Any]] = None
        if page_id:
            with _notion_errors("load the task from Notion"):
                raw_page = self.client.pages.retrieve(page_id=page_id)
            if raw_page.get("in_trash") or raw_page.get("archived"):
                raise NotionError("The selected task is in the Notion trash. Restore it or pick another task.")
            existing_task = self._page_to_task(raw_page, mapping)
        else:
            existing_task = self.find_task_by_title(task_name)

        updated_props: Dict[str, Any] = {}

        # 1. Title: only on creation, so existing pages are never renamed.
        if not existing_task:
            updated_props[self._title_prop_name(mapping)] = {
                "title": [{"type": "text", "text": {"content": task_name}}]
            }

        # 2. Pomodoros increment
        new_poms = (existing_task["pomodoros"] if existing_task else 0) + pomodoros_count
        if mapping.get("pomodoros"):
            updated_props[mapping["pomodoros"][0]] = {"number": new_poms}

        # 3. Time Spent increment
        new_time = (existing_task["time_spent"] if existing_task else 0) + duration_minutes
        if mapping.get("time_spent"):
            updated_props[mapping["time_spent"][0]] = {"number": new_time}

        # 4. Status update
        applied_status: Optional[str] = None
        if mapping.get("status"):
            prop_name, prop_type = mapping["status"]
            applied_status = _choose_status(
                prop_name=prop_name,
                prop_type=prop_type,
                schema_prop=properties_schema.get(prop_name, {}),
                requested=status,
                mark_completed=mark_completed,
                current_status=existing_task["status"] if existing_task else None,
            )
            if applied_status:
                updated_props[prop_name] = {prop_type: {"name": applied_status}}

        # 5. Project / Client: set on creation, merged/filled-if-empty on update.
        project_updated = False
        if project_client and mapping.get("project_client"):
            prop_name, prop_type = mapping["project_client"]
            existing_prop = None
            if existing_task:
                existing_prop = existing_task["raw_page"].get("properties", {}).get(prop_name, {})
            payload = self._project_payload(prop_type, project_client, existing_prop)
            if payload:
                updated_props[prop_name] = payload
                project_updated = True

        # 6. Session Date (only if date column is NOT deadline)
        if mapping.get("session_date"):
            prop_name, _ = mapping["session_date"]
            updated_props[prop_name] = {"date": {"start": now.isoformat()}}

        with _notion_errors("save the task to Notion"):
            if existing_task:
                page = self.client.pages.update(page_id=existing_task["id"], properties=updated_props)
                action = "updated"
                title = existing_task["title"] or task_name
            else:
                parent_arg = {"data_source_id": data_source_id} if data_source_id else {"database_id": self.database_id}
                try:
                    page = self.client.pages.create(parent=parent_arg, properties=updated_props)
                except APIResponseError:
                    if "data_source_id" not in parent_arg:
                        raise
                    page = self.client.pages.create(
                        parent={"database_id": self.database_id},
                        properties=updated_props,
                    )
                action = "created"
                title = task_name

        new_id = page.get("id") or (existing_task["id"] if existing_task else "")
        return {
            "action": action,
            "id": new_id,
            "title": title,
            "url": page.get("url") or f"https://notion.so/{new_id.replace('-', '')}",
            "pomodoros": new_poms,
            "time_spent": new_time,
            "project_updated": project_updated,
            "status": applied_status,
            "updated_properties": list(updated_props.keys()),
        }
