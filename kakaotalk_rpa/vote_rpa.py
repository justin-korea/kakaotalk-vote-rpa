"""카카오톡 오픈채팅 투표 댓글 URL 추출 RPA (Accessibility API)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import yaml

from kakaotalk_rpa.ax import (
    AXNode,
    AccessibilityError,
    activate_app,
    app_root,
    click,
    collect_text_nodes,
    find_all,
    find_first,
    find_kakaotalk_pid,
    find_scroll_container,
    scroll_down,
    wait_for,
)
from kakaotalk_rpa.search import open_room_by_search
from kakaotalk_rpa.url_extractor import extract_urls_from_texts


@dataclass
class RPAConfig:
    app_name: str = "KakaoTalk"
    room_name: str = ""
    labels: Dict[str, str] = field(default_factory=dict)
    max_scroll: int = 10
    scroll_pause_sec: float = 1.0
    find_element_sec: float = 15.0
    after_click_sec: float = 1.5

    @classmethod
    def load(cls, path: Path) -> "RPAConfig":
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        labels = data.get("labels") or {}
        comments = data.get("comments") or {}
        timeouts = data.get("timeouts") or {}
        return cls(
            app_name=data.get("app_name", "KakaoTalk"),
            room_name=data.get("room_name", ""),
            labels={
                "talk_board": labels.get("talk_board", "톡게시판"),
                "vote": labels.get("vote", "투표"),
                "ongoing": labels.get("ongoing", "진행"),
            },
            max_scroll=int(comments.get("max_scroll", 10)),
            scroll_pause_sec=float(comments.get("scroll_pause_sec", 1.0)),
            find_element_sec=float(timeouts.get("find_element_sec", 15.0)),
            after_click_sec=float(timeouts.get("after_click_sec", 1.5)),
        )


@dataclass
class RPAResult:
    urls: List[str]
    texts: List[str]
    steps: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url_count": len(self.urls),
            "urls": self.urls,
            "text_sample": self.texts[:30],
            "steps": self.steps,
        }


class KakaoVoteRPA:
    def __init__(self, config: RPAConfig):
        self.config = config
        self.pid: Optional[int] = None
        self.steps: List[str] = []

    def _log(self, message: str) -> None:
        self.steps.append(message)
        print(f"[RPA] {message}")

    def _root_factory(self) -> Any:
        if self.pid is None:
            raise AccessibilityError("앱이 연결되지 않았습니다.")
        return app_root(self.pid)

    def connect(self) -> None:
        self.pid = find_kakaotalk_pid(self.config.app_name)
        activate_app(self.pid)
        self._log(f"카카오톡 연결 (PID={self.pid})")

    def _click_by_label(self, label: str, *, roles: Optional[List[str]] = None) -> AXNode:
        self._log(f"'{label}' 요소 탐색 중...")
        node = wait_for(
            self._root_factory,
            timeout_sec=self.config.find_element_sec,
            title_contains=label,
            roles=roles,
        )
        if not node.title and node.role not in ("AXButton", "AXMenuItem", "AXCell", "AXRow"):
            # 라벨이 value/description에만 있는 경우 주변 클릭 가능 요소 탐색
            alt = find_first(
                self._root_factory(),
                title_contains=label,
                roles=["AXButton", "AXCell", "AXRow", "AXMenuItem", "AXLink"],
            )
            if alt:
                node = alt

        method = click(node.element)
        self._log(f"'{label}' 클릭 완료 ({method}) {node.summary()}")
        time.sleep(self.config.after_click_sec)
        return node

    def open_room(self) -> None:
        room = self.config.room_name.strip()
        if not room:
            self._log("room_name 미설정 — 현재 화면에서 계속합니다.")
            return

        self._log(f"검색으로 오픈채팅방 '{room}' 진입 시도...")
        result = open_room_by_search(
            self.pid,
            room,
            pause_sec=self.config.after_click_sec,
            expected_name=room,
        )
        title = result.window_title or result.matched_label or room
        self._log(
            f"채팅방 진입: opened={result.opened} title={title!r} matched={result.matched_label!r}"
        )
        if not result.opened:
            raise AccessibilityError(f"채팅방 윈도우를 열지 못했습니다: {room}")
        time.sleep(self.config.after_click_sec)

    def open_talk_board(self) -> None:
        self._click_by_label(self.config.labels["talk_board"])

    def open_vote_menu(self) -> None:
        self._click_by_label(self.config.labels["vote"])

    def open_first_ongoing_vote(self) -> None:
        label = self.config.labels["ongoing"]
        root = self._root_factory()

        # 진행 중 탭/필터가 있으면 먼저 클릭
        tab = find_first(root, title_contains=label)
        if tab and tab.role in ("AXButton", "AXTab", "AXRadioButton", "AXMenuItem"):
            method = click(tab.element)
            self._log(f"진행 중 필터 클릭 ({method}): {tab.summary()}")
            time.sleep(self.config.after_click_sec)
            root = self._root_factory()

        # 투표 목록에서 첫 번째 클릭 가능한 행 선택
        candidates = find_all(
            root,
            roles=["AXRow", "AXCell", "AXButton", "AXStaticText"],
            max_depth=25,
        )
        vote_row: Optional[AXNode] = None
        for node in candidates:
            blob = " ".join([node.title, node.value, node.description])
            if label in blob and node.role in ("AXRow", "AXCell", "AXButton"):
                vote_row = node
                break
            if node.role in ("AXRow", "AXCell") and (node.title or node.value):
                vote_row = node
                break

        if not vote_row:
            raise AccessibilityError(
                "진행 중인 투표 항목을 찾지 못했습니다. "
                "ax_inspect.py 로 투표 목록 UI 구조를 확인하세요."
            )

        method = click(vote_row.element)
        self._log(f"투표 상세 진입 ({method}): {vote_row.summary()}")
        time.sleep(self.config.after_click_sec)

    def scroll_comments(self) -> None:
        root = self._root_factory()
        scroll_node = find_scroll_container(root)
        if not scroll_node:
            self._log("스크롤 영역을 찾지 못해 스크롤을 건너뜁니다.")
            return

        for i in range(self.config.max_scroll):
            if not scroll_down(scroll_node.element):
                self._log("더 이상 스크롤할 수 없습니다.")
                break
            self._log(f"댓글 영역 스크롤 ({i + 1}/{self.config.max_scroll})")
            time.sleep(self.config.scroll_pause_sec)

    def collect_comments(self) -> List[str]:
        root = self._root_factory()
        texts = collect_text_nodes(root, min_length=2)

        # UI 크롬(메뉴 라벨) 제거 — 너무 짧거나 메뉴성 텍스트 필터
        skip = {
            self.config.labels.get("talk_board", ""),
            self.config.labels.get("vote", ""),
            self.config.labels.get("ongoing", ""),
            "톡게시판",
            "투표",
            "댓글",
        }
        filtered = [
            t for t in texts
            if t not in skip and not (len(t) <= 4 and t in skip)
        ]
        self._log(f"수집된 텍스트 블록: {len(filtered)}개")
        return filtered

    def run(self) -> RPAResult:
        self.connect()
        self.open_room()
        self.open_talk_board()
        self.open_vote_menu()
        self.open_first_ongoing_vote()
        self.scroll_comments()
        texts = self.collect_comments()
        urls = extract_urls_from_texts(texts)
        self._log(f"추출된 URL: {len(urls)}개")
        return RPAResult(urls=urls, texts=texts, steps=self.steps)


def run_from_config(config_path: Path) -> RPAResult:
    config = RPAConfig.load(config_path)
    return KakaoVoteRPA(config).run()
