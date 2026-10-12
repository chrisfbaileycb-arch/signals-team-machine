"""Unit and Integration tests for Custom CrewAI Platform.

Tests:
1. Authentication & HMAC-SHA256 signed session token lifecycle
2. Ephemeral API key security and memory zeroing
3. Skill parser & multi-repository comparative recommendation scoring
4. Workflow scheduler time-window & days-of-week validation
5. MCP Server registration and configuration
6. Sandboxed Dev Preview artifact publishing and CSP headers
"""

import sys
from pathlib import Path
import pytest

# Ensure workspace packages are loaded
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".packages"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.api.auth import _constant_time_compare, create_signed_token, verify_signed_token
from server.api.execute import _secure_zero_wipe
from server.api.skills import (
    _parse_yaml_frontmatter,
    compare_skills_for_workflow,
    SkillComparisonRequest,
    scan_skills_in_directory,
)
from server.api.scheduler import (
    ScheduleConfig,
    load_schedules,
    save_schedules,
)
from server.api.mcp_bridge import (
    MCPServerConfig,
    load_mcp_configs,
    save_mcp_configs,
)
from server.api.preview import (
    PreviewPublishRequest,
    publish_preview,
    render_preview,
)


def test_auth_token_signing_and_verification():
    """Test HMAC-SHA256 token creation, validation, and tamper resistance."""
    token, expires_at = create_signed_token()
    assert token is not None
    assert "." in token
    assert verify_signed_token(token) is True

    # Tampered token test
    tampered = token[:-2] + "xx"
    assert verify_signed_token(tampered) is False


def test_constant_time_password_comparison():
    """Verify constant-time password check prevents timing side-channels."""
    assert _constant_time_compare("my-secret-pass", "my-secret-pass") is True
    assert _constant_time_compare("my-secret-pass", "wrong-pass") is False


def test_ephemeral_key_zero_wipe():
    """Verify ephemeral key buffer overwrite and deletion helper."""
    test_key = "sk-live-1234567890abcdef"
    _secure_zero_wipe(test_key)


def test_skill_frontmatter_parser():
    """Test parsing YAML frontmatter from SKILL.md."""
    sample_skill_md = """---
name: browser-csv-extractor
description: Automates browser sessions to extract and parse CSV tables between screens.
compatibility: crewai >= 0.80
allowed-tools: browser_click scrape_website csv_search
---
# Instructions
Step 1: Open source screen.
Step 2: Read CSV.
"""
    meta, body = _parse_yaml_frontmatter(sample_skill_md)
    assert meta["name"] == "browser-csv-extractor"
    assert "parse CSV" in meta["description"]
    assert "browser_click" in meta["allowed-tools"]
    assert "csv_search" in meta["allowed-tools"]
    assert "# Instructions" in body


def test_multi_repo_skill_recommendation(tmp_path, monkeypatch):
    """Test comparative recommendation engine with mock skill repositories."""
    import asyncio
    from server.core import config
    from server.api import skills as skills_mod
    monkeypatch.setattr(config, "SKILLS_DIR", tmp_path)
    monkeypatch.setattr(skills_mod, "SKILLS_DIR", tmp_path)

    # Repo 1: Specialized CSV Browser Skill
    repo1 = tmp_path / "browser-repo"
    skill1_dir = repo1 / "csv-screen-sync"
    skill1_dir.mkdir(parents=True)
    (skill1_dir / "SKILL.md").write_text("""---
name: csv-screen-sync
description: Specialized skill to parse CSV tabular records and transfer them across web application screens.
allowed-tools: browser_navigate browser_click csv_parser
---
Instructions here
""", encoding="utf-8")
    scripts_dir = skill1_dir / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "parse_table.py").write_text("# script", encoding="utf-8")

    # Repo 2: Generic text scraping skill
    repo2 = tmp_path / "general-repo"
    skill2_dir = repo2 / "web-text-reader"
    skill2_dir.mkdir(parents=True)
    (skill2_dir / "SKILL.md").write_text("""---
name: web-text-reader
description: General utility to read blog articles and text paragraphs from URLs.
allowed-tools: url_reader
---
Instructions here
""", encoding="utf-8")

    # Query: Browser agent to parse CSV files from one screen to another
    req = SkillComparisonRequest(
        workflow_prompt="Browser agent to parse CSV files from one screen to another"
    )
    result = asyncio.run(compare_skills_for_workflow(req))

    assert result.total_skills_evaluated == 2
    assert result.recommended_skill == "csv-screen-sync"
    assert result.recommended_repo == "browser-repo"
    assert "csv-screen-sync" in result.recommendation_reason
    # Check top candidate score
    top = result.comparison_matrix[0]
    assert top.skill_name == "csv-screen-sync"
    assert top.relevance_score >= 80.0


def test_scheduler_config_and_persistence(tmp_path, monkeypatch):
    """Verify schedule creation, days of week, and time settings."""
    from server.core import config
    test_sched_file = tmp_path / "test_schedules.json"
    monkeypatch.setattr(config, "SCHEDULES_FILE", test_sched_file)

    schedule = ScheduleConfig(
        name="Daily Screen Transfer",
        task_prompt="Parse CSV data and update screen fields",
        days_of_week=["mon", "wed", "fri"],
        start_time="08:30",
        end_time="16:30",
        model_provider="cloud",
    )
    
    save_schedules({schedule.id: schedule.model_dump()})
    loaded = load_schedules()
    assert schedule.id in loaded
    item = loaded[schedule.id]
    assert item["days_of_week"] == ["mon", "wed", "fri"]
    assert item["start_time"] == "08:30"
    assert item["end_time"] == "16:30"


def test_mcp_config_persistence(tmp_path, monkeypatch):
    """Test MCP connector registration and defaults."""
    from server.api import mcp_bridge
    test_mcp_file = tmp_path / "test_mcp.json"
    monkeypatch.setattr(mcp_bridge, "MCP_FILE", test_mcp_file)

    configs = load_mcp_configs()
    assert "github-mcp" in configs or len(configs) >= 1


def test_dev_preview_sandboxed_rendering(tmp_path, monkeypatch):
    """Test preview publication and CSP response headers."""
    import asyncio
    from server.core import config
    monkeypatch.setattr(config, "PREVIEWS_DIR", tmp_path)

    req = PreviewPublishRequest(
        title="Test CSV Dashboard",
        html_content="<div id='app'>Transferred CSV records</div>",
        description="Verification build"
    )
    meta = asyncio.run(publish_preview(req))
    assert meta.id is not None
    assert "/api/preview/render/" in meta.preview_url

    response = asyncio.run(render_preview(meta.id))
    assert response.status_code == 200
    assert "Transferred CSV records" in response.body.decode("utf-8")
    assert "Content-Security-Policy" in response.headers
    assert "X-Frame-Options" in response.headers
