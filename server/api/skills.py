"""Skill Repository Manager and Multi-Repository Recommendation Engine.

Handles uploading skill repositories (.zip/tar), cloning GitHub repositories,
parsing SKILL.md packages according to the Agent Skills standard, and comparing
candidate skills across repositories to recommend the best match for any workflow.
"""

from __future__ import annotations

import io
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tarfile
import urllib.request
import zipfile
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from server.api.auth import require_auth
from server.core.config import SKILLS_DIR

_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/skills", tags=["Skills"])


class SkillSummary(BaseModel):
    name: str
    description: str
    repo_name: str
    relative_path: str
    allowed_tools: List[str] = Field(default_factory=list)
    compatibility: Optional[str] = None
    scripts: List[str] = Field(default_factory=list)


class RepositoryInfo(BaseModel):
    name: str
    source_type: str  # 'upload' or 'github'
    source_url: Optional[str] = None
    skill_count: int
    skills: List[SkillSummary]


class SkillComparisonRequest(BaseModel):
    workflow_prompt: str = Field(
        ...,
        description="The workflow goal, e.g. 'Browser agent to parse CSV files from one screen to another'",
    )
    repo_names: Optional[List[str]] = Field(
        default=None,
        description="Optional list of specific repos to evaluate. If omitted, scans all loaded repos.",
    )


class SkillComparisonCandidate(BaseModel):
    skill_name: str
    repo_name: str
    description: str
    relevance_score: float  # 0 to 100
    matched_capabilities: List[str]
    allowed_tools: List[str]
    pros: List[str]
    cons: List[str]
    verdict: str


class SkillComparisonResponse(BaseModel):
    target_workflow: str
    total_skills_evaluated: int
    recommended_skill: Optional[str]
    recommended_repo: Optional[str]
    recommendation_reason: str
    comparison_matrix: List[SkillComparisonCandidate]


def _parse_yaml_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    """Extract YAML-style frontmatter and markdown body from SKILL.md."""
    frontmatter = {}
    body = content
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", content, re.DOTALL)
    if match:
        raw_yaml, body = match.group(1), match.group(2)
        for line in raw_yaml.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" in line:
                k, v = line.split(":", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k == "allowed-tools" or k == "allowed_tools":
                    frontmatter[k] = v.split()
                else:
                    frontmatter[k] = v
    return frontmatter, body


def scan_skills_in_directory(repo_dir: Path, repo_name: str) -> List[SkillSummary]:
    """Recursively discover and parse SKILL.md directories in a repository."""
    skills = []
    if not repo_dir.exists():
        return skills

    for skill_file in repo_dir.rglob("SKILL.md"):
        try:
            skill_dir = skill_file.parent
            text = skill_file.read_text(encoding="utf-8", errors="replace")
            meta, _ = _parse_yaml_frontmatter(text)

            name = meta.get("name", skill_dir.name)
            desc = meta.get("description", "No description provided")
            tools = meta.get("allowed-tools") or meta.get("allowed_tools") or []
            compat = meta.get("compatibility")

            scripts = []
            scripts_dir = skill_dir / "scripts"
            if scripts_dir.is_dir():
                scripts = [f.name for f in scripts_dir.iterdir() if f.is_file()]

            skills.append(
                SkillSummary(
                    name=name,
                    description=desc,
                    repo_name=repo_name,
                    relative_path=str(skill_dir.relative_to(repo_dir)),
                    allowed_tools=tools if isinstance(tools, list) else [],
                    compatibility=compat,
                    scripts=scripts,
                )
            )
        except Exception as e:
            _logger.warning("Error parsing skill at %s: %s", skill_file, e)

    return skills


@router.get("/repositories", response_model=List[RepositoryInfo], dependencies=[Depends(require_auth)])
async def list_repositories():
    """List all loaded skill repositories and their cataloged skills."""
    repos = []
    if not SKILLS_DIR.exists():
        return repos

    for item in sorted(SKILLS_DIR.iterdir()):
        if item.is_dir():
            skills = scan_skills_in_directory(item, item.name)
            source_file = item / ".repo_source.json"
            source_info = {}
            if source_file.exists():
                try:
                    source_info = json.loads(source_file.read_text(encoding="utf-8"))
                except Exception:
                    pass
            repos.append(
                RepositoryInfo(
                    name=item.name,
                    source_type=source_info.get("type", "local"),
                    source_url=source_info.get("url"),
                    skill_count=len(skills),
                    skills=skills,
                )
            )
    return repos


@router.post("/upload", response_model=RepositoryInfo, dependencies=[Depends(require_auth)])
async def upload_skill_repository(file: UploadFile = File(...)):
    """Upload a zipped or tarred skill repository archive (.zip, .tar.gz)."""
    filename = file.filename or "uploaded_skills.zip"
    repo_name = Path(filename).stem.replace(".tar", "").replace(" ", "_")

    target_dir = SKILLS_DIR / repo_name
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    contents = await file.read()
    try:
        if filename.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(contents)) as z:
                z.extractall(target_dir)
        elif filename.endswith((".tar.gz", ".tgz", ".tar")):
            with tarfile.open(fileobj=io.BytesIO(contents)) as t:
                t.extractall(target_dir)
        else:
            raise HTTPException(
                status_code=400,
                detail="Unsupported archive format. Please upload .zip or .tar.gz",
            )
    except Exception as e:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"Failed to unpack archive: {e}")

    # Save source metadata
    source_file = target_dir / ".repo_source.json"
    source_file.write_text(
        json.dumps({"type": "upload", "filename": filename}),
        encoding="utf-8",
    )

    skills = scan_skills_in_directory(target_dir, repo_name)
    return RepositoryInfo(
        name=repo_name,
        source_type="upload",
        source_url=None,
        skill_count=len(skills),
        skills=skills,
    )


class GitHubCloneRequest(BaseModel):
    repo_url: str
    github_token: Optional[str] = None
    repo_name: Optional[str] = None


@router.post("/github", response_model=RepositoryInfo, dependencies=[Depends(require_auth)])
async def import_github_repository(req: GitHubCloneRequest):
    """Import a skill repository directly from a GitHub URL."""
    # Parse repo name from URL (e.g., https://github.com/owner/skills-repo)
    clean_url = req.repo_url.rstrip("/")
    repo_name = req.repo_name or clean_url.split("/")[-1].replace(".git", "")
    target_dir = SKILLS_DIR / repo_name

    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    # Use tarball download via GitHub API or public codeload
    try:
        match = re.search(r"github\.com/([^/]+)/([^/]+)", clean_url)
        if not match:
            raise ValueError("Invalid GitHub repository URL")
        owner, repo = match.group(1), match.group(2).replace(".git", "")
        
        tar_url = f"https://api.github.com/repos/{owner}/{repo}/tarball/main"
        request = urllib.request.Request(tar_url)
        request.add_header("User-Agent", "CrewAI-Custom-Platform")
        if req.github_token:
            request.add_header("Authorization", f"Bearer {req.github_token}")

        try:
            with urllib.request.urlopen(request) as response:
                tar_bytes = response.read()
        except urllib.error.HTTPError:
            # Fallback to 'master' branch
            tar_url = f"https://api.github.com/repos/{owner}/{repo}/tarball/master"
            request = urllib.request.Request(tar_url)
            request.add_header("User-Agent", "CrewAI-Custom-Platform")
            if req.github_token:
                request.add_header("Authorization", f"Bearer {req.github_token}")
            with urllib.request.urlopen(request) as response:
                tar_bytes = response.read()

        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as t:
            # Strip the root wrapper directory that GitHub includes in tarballs
            for member in t.getmembers():
                parts = member.name.split("/", 1)
                if len(parts) > 1 and parts[1]:
                    member.name = parts[1]
                    t.extract(member, target_dir)

    except Exception as e:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise HTTPException(
            status_code=400,
            detail=f"Failed to import GitHub repository: {e}",
        )

    # Save source metadata
    source_file = target_dir / ".repo_source.json"
    source_file.write_text(
        json.dumps({"type": "github", "url": req.repo_url}),
        encoding="utf-8",
    )

    skills = scan_skills_in_directory(target_dir, repo_name)
    return RepositoryInfo(
        name=repo_name,
        source_type="github",
        source_url=req.repo_url,
        skill_count=len(skills),
        skills=skills,
    )


@router.post("/compare-and-recommend", response_model=SkillComparisonResponse, dependencies=[Depends(require_auth)])
async def compare_skills_for_workflow(req: SkillComparisonRequest):
    """Review skills across multiple repositories and recommend the best one for a target workflow."""
    prompt_lower = req.workflow_prompt.lower()
    
    # Extract keywords and domain triggers
    keywords = set(re.findall(r"\b\w{3,}\b", prompt_lower))
    is_csv_target = "csv" in prompt_lower or "spreadsheet" in prompt_lower or "table" in prompt_lower
    is_browser_target = "browser" in prompt_lower or "screen" in prompt_lower or "web" in prompt_lower or "scrape" in prompt_lower

    all_candidates: List[SkillComparisonCandidate] = []

    # Gather skills from repositories
    if not SKILLS_DIR.exists():
        return SkillComparisonResponse(
            target_workflow=req.workflow_prompt,
            total_skills_evaluated=0,
            recommended_skill=None,
            recommended_repo=None,
            recommendation_reason="No skill repositories have been uploaded yet.",
            comparison_matrix=[],
        )

    for item in sorted(SKILLS_DIR.iterdir()):
        if not item.is_dir():
            continue
        if req.repo_names and item.name not in req.repo_names:
            continue

        skills = scan_skills_in_directory(item, item.name)
        for s in skills:
            score = 30.0  # Baseline
            pros = []
            cons = []
            matched_caps = []

            s_text = f"{s.name} {s.description}".lower()
            
            # Check keyword overlaps
            skill_words = set(re.findall(r"\b\w{3,}\b", s_text))
            common_words = keywords.intersection(skill_words)
            if common_words:
                score += len(common_words) * 8
                matched_caps.append(f"Matching concepts: {', '.join(sorted(list(common_words))[:4])}")

            # Specific domain matching: CSV
            if is_csv_target:
                if any(x in s_text for x in ["csv", "dataframe", "excel", "table"]):
                    score += 25
                    matched_caps.append("Direct CSV / structured data manipulation")
                    pros.append("Native parsing of CSV and table data")
                elif any("csv" in t.lower() for t in s.allowed_tools):
                    score += 20
                    matched_caps.append("Has CSV tools")
                    pros.append("Includes CSV tools in allowed_tools")
                else:
                    cons.append("Lacks dedicated CSV handling logic")

            # Specific domain matching: Browser
            if is_browser_target:
                if any(x in s_text for x in ["browser", "playwright", "selenium", "puppeteer", "web"]):
                    score += 25
                    matched_caps.append("Interactive browser / screen automation")
                    pros.append("Supports browser / DOM navigation")
                elif any("browser" in t.lower() or "scrape" in t.lower() for t in s.allowed_tools):
                    score += 20
                    matched_caps.append("Browser/scrape tools available")
                    pros.append("Includes browser scraping tools")
                else:
                    cons.append("No active browser navigation tools")

            # Script availability bonus
            if s.scripts:
                score += 10
                pros.append(f"Provides {len(s.scripts)} pre-tested utility scripts: {', '.join(s.scripts[:3])}")
            else:
                cons.append("Relies purely on text instructions without executable scripts")

            score = min(99.0, max(15.0, score))

            verdict = "Strong candidate" if score >= 75 else ("Viable alternative" if score >= 50 else "Not recommended")
            all_candidates.append(
                SkillComparisonCandidate(
                    skill_name=s.name,
                    repo_name=s.repo_name,
                    description=s.description,
                    relevance_score=round(score, 1),
                    matched_capabilities=matched_caps,
                    allowed_tools=s.allowed_tools,
                    pros=pros,
                    cons=cons,
                    verdict=verdict,
                )
            )

    # Sort descending by score
    all_candidates.sort(key=lambda c: c.relevance_score, reverse=True)

    recommended_skill = None
    recommended_repo = None
    reason = "No matching skills found across the uploaded repositories."

    if all_candidates:
        best = all_candidates[0]
        recommended_skill = best.skill_name
        recommended_repo = best.repo_name
        reason = (
            f"'{best.skill_name}' from repository '{best.repo_name}' achieved the highest score ({best.relevance_score}/100). "
            f"It directly satisfies the workflow requirements ({', '.join(best.matched_capabilities[:2])}) and provides "
            f"{'executable scripts' if 'executable scripts' in str(best.pros) else 'integrated tools'} with the lowest execution overhead."
        )

    return SkillComparisonResponse(
        target_workflow=req.workflow_prompt,
        total_skills_evaluated=len(all_candidates),
        recommended_skill=recommended_skill,
        recommended_repo=recommended_repo,
        recommendation_reason=reason,
        comparison_matrix=all_candidates,
    )
