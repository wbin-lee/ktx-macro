"""KTX(코레일) / SRT 공통 서비스 추상화.

korail2 와 SRT 라이브러리의 API/예외 모델이 서로 달라서 메인 매크로 루프가
양쪽을 모두 다루기 번거롭다. 이 모듈은 두 서비스에 동일한 인터페이스를 씌우고
예외를 통합된 집합으로 번역해 매크로 루프가 서비스를 모르고 동작하도록 한다.

서비스별로 다음을 캡슐화한다:
- 로그인 (Korail 은 DynaPath 패치 동반)
- 열차 검색 → NormalizedTrain 리스트
- 예약 → 원본 reservation 객체 (그대로 출력/알림에 사용)
- 서버측 예약 목록 조회 (위장응답 검증용)
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Any, Optional


class MacroDetectedError(Exception):
    """서비스가 매크로 의심으로 차단/경고했음 — 강한 백오프 필요."""


class SessionExpiredError(Exception):
    """세션 만료. Korail P058 / SRTNotLoggedInError 모두 여기로 번역된다."""


class NoTrainsError(Exception):
    """조건에 맞는 열차 없음 — 짧게 재시도."""


class JustSoldOutError(Exception):
    """검색→예약 사이에 좌석이 사라짐 — 해당 후보만 스킵."""


class ServiceError(Exception):
    """그 외 서비스측 오류 (메시지 그대로 노출)."""


@dataclass
class NormalizedTrain:
    raw: Any            # 원본 train 객체 — reserve() 에 다시 넘겨줘야 함
    label: str          # 사람이 읽는 한 줄 표현 (e.g. "KTX 101 060000->084000")
    dep_date: str       # YYYYMMDD
    dep_time: str       # HHMMSS (HHMM 만 주는 서비스는 "00" 패딩)
    has_requested_seat: bool  # 요청한 좌석 등급(일반/특실)이 현재 잡힌다고 보이는가


class TrainService(abc.ABC):
    NAME: str = ""

    @abc.abstractmethod
    def login(self, user_id: str, password: str) -> None:
        ...

    @abc.abstractmethod
    def relogin(self, user_id: str, password: str) -> None:
        """주기적 세션 갱신. 필요하면 토큰/패치도 다시 초기화한다."""

    @abc.abstractmethod
    def search(
        self,
        dep: str,
        arr: str,
        date_str: str,
        time_str: str,
        train_type: str,
        adults: int,
        seat: str,
    ) -> list[NormalizedTrain]:
        ...

    @abc.abstractmethod
    def reserve(self, train: NormalizedTrain, adults: int, seat: str):
        """원본 예약 객체 반환. SoldOutError 는 JustSoldOutError 로 번역한다."""

    @abc.abstractmethod
    def list_reservations(self) -> list:
        ...

    @staticmethod
    @abc.abstractmethod
    def get_rsv_id(rsv) -> Optional[str]:
        ...


# ---------------------------------------------------------------------------
# Korail (KTX) 어댑터
# ---------------------------------------------------------------------------

class KorailService(TrainService):
    NAME = "코레일"

    def __init__(self) -> None:
        self._korail = None

    def login(self, user_id: str, password: str) -> None:
        from korail2 import Korail
        from dynapath import patch_korail

        self._korail = Korail(user_id, password, auto_login=False)
        patch_korail(self._korail)
        self._korail.login(user_id, password)

    def relogin(self, user_id: str, password: str) -> None:
        from dynapath import patch_korail

        # DynaPath 엔진 재초기화 — app_start_ts 노화 방지
        patch_korail(self._korail)
        self._korail.login(user_id, password)

    def search(self, dep, arr, date_str, time_str, train_type, adults, seat):
        from korail2 import (
            AdultPassenger,
            KorailError,
            NeedToLoginError,
            NoResultsError,
            TrainType,
        )

        try:
            trains = self._korail.search_train(
                dep,
                arr,
                date=date_str,
                time=time_str,
                train_type=getattr(TrainType, train_type),
                passengers=[AdultPassenger(adults)],
                include_no_seats=True,
            )
        except NoResultsError:
            raise NoTrainsError()
        except NeedToLoginError:
            raise SessionExpiredError()
        except KorailError as e:
            msg = str(e)
            if "MACRO" in msg.upper() or "매크로" in msg:
                raise MacroDetectedError(msg)
            raise ServiceError(msg)

        seat_method = "has_general_seat" if seat == "general" else "has_special_seat"
        out: list[NormalizedTrain] = []
        for t in trains:
            fn = getattr(t, seat_method, None)
            has = bool(fn()) if callable(fn) else True
            label = (
                f"{getattr(t, 'train_type_name', '?')} "
                f"{getattr(t, 'train_no', '?')} "
                f"{getattr(t, 'dep_time', '?')}->"
                f"{getattr(t, 'arr_time', '?')}"
            )
            out.append(
                NormalizedTrain(
                    raw=t,
                    label=label,
                    dep_date=getattr(t, "dep_date", "") or "",
                    dep_time=getattr(t, "dep_time", "") or "",
                    has_requested_seat=has,
                )
            )
        return out

    def reserve(self, train, adults, seat):
        from korail2 import AdultPassenger, ReserveOption, SoldOutError

        option = (
            ReserveOption.GENERAL_ONLY
            if seat == "general"
            else ReserveOption.SPECIAL_ONLY
        )
        try:
            return self._korail.reserve(
                train.raw,
                passengers=[AdultPassenger(adults)],
                option=option,
            )
        except SoldOutError:
            raise JustSoldOutError()
        # NeedToLoginError / KorailError 는 호출측에서 직접 잡도록 그대로 던진다.

    def list_reservations(self):
        return self._korail.reservations()

    @staticmethod
    def get_rsv_id(rsv):
        return getattr(rsv, "rsv_id", None) or getattr(rsv, "h_pnr_no", None)


# ---------------------------------------------------------------------------
# SRT 어댑터
# ---------------------------------------------------------------------------

class SRTService(TrainService):
    NAME = "SRT"

    def __init__(self) -> None:
        self._srt = None

    def login(self, user_id: str, password: str) -> None:
        from SRT import SRT

        self._srt = SRT(user_id, password, auto_login=False)
        self._srt.login(user_id, password)

    def relogin(self, user_id: str, password: str) -> None:
        self._srt.login(user_id, password)

    def search(self, dep, arr, date_str, time_str, train_type, adults, seat):
        # SRT 는 단일 운영사라 train_type 필터 의미 없음 — 무시.
        from SRT import SRTError, SRTNotLoggedInError, SRTResponseError

        try:
            trains = self._srt.search_train(
                dep,
                arr,
                date=date_str,
                time=time_str,
                available_only=False,
            )
        except SRTNotLoggedInError:
            raise SessionExpiredError()
        except SRTResponseError as e:
            # SRT 는 '조회된 열차가 없습니다' 류도 SRTResponseError 로 던진다.
            msg = str(e)
            if _looks_like_no_results(msg):
                raise NoTrainsError()
            raise ServiceError(msg)
        except SRTError as e:
            raise ServiceError(str(e))

        out: list[NormalizedTrain] = []
        for t in trains:
            if seat == "general":
                has = t.general_seat_available()
            else:
                has = t.special_seat_available()
            dep_time = getattr(t, "dep_time", "") or ""
            # SRT 는 HHMM, Korail 은 HHMMSS — Normalized 는 HHMMSS 로 통일.
            if len(dep_time) == 4:
                dep_time = dep_time + "00"
            arr_time = getattr(t, "arr_time", "") or ""
            label = (
                f"{getattr(t, 'train_name', 'SRT')} "
                f"{getattr(t, 'train_number', '?')} "
                f"{getattr(t, 'dep_time', '?')}->"
                f"{arr_time}"
            )
            out.append(
                NormalizedTrain(
                    raw=t,
                    label=label,
                    dep_date=getattr(t, "dep_date", "") or "",
                    dep_time=dep_time,
                    has_requested_seat=has,
                )
            )
        return out

    def reserve(self, train, adults, seat):
        from SRT import Adult, SeatType, SRTNotLoggedInError, SRTResponseError

        special = (
            SeatType.GENERAL_ONLY if seat == "general" else SeatType.SPECIAL_ONLY
        )
        try:
            return self._srt.reserve(
                train.raw,
                passengers=[Adult(adults)],
                special_seat=special,
            )
        except SRTNotLoggedInError:
            raise SessionExpiredError()
        except SRTResponseError as e:
            msg = str(e)
            # SRT 는 "잔여석이 없습니다" / "매진" 류 메시지를 SRTResponseError 로 던진다.
            if any(k in msg for k in ("매진", "잔여", "없습니다", "SOLD")):
                raise JustSoldOutError()
            raise ServiceError(msg)

    def list_reservations(self):
        return self._srt.get_reservations()

    @staticmethod
    def get_rsv_id(rsv):
        # SRTReservation 의 식별자 후보를 순서대로 시도.
        for attr in ("reservation_number", "rsv_no", "pnr_no"):
            val = getattr(rsv, attr, None)
            if val:
                return str(val)
        return None


def _looks_like_no_results(msg: str) -> bool:
    """SRT 응답 메시지가 '검색 결과 없음' 류인지 휴리스틱."""
    return any(
        m in msg for m in ("조회된 열차가 없습니다", "조회결과", "없습니다")
    )


def build_service(name: str) -> TrainService:
    name = name.lower()
    if name in ("ktx", "korail"):
        return KorailService()
    if name == "srt":
        return SRTService()
    raise ValueError(f"Unknown service: {name}")
