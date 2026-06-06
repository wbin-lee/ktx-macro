#!/usr/bin/env python3
"""KTX(코레일) / SRT 취소표 자동 예약 매크로.

사용 예 (KTX, 기본값):
    python korail_macro.py --month 6 --day 15 --hour 9 --minute 0 \
        --dep 서울 --arr 부산 --seat general

사용 예 (SRT):
    python korail_macro.py --service srt --month 6 --day 15 --hour 9 --minute 0 \
        --dep 수서 --arr 부산 --seat general

로그인 정보는 환경변수로 전달하거나 실행 시 프롬프트에 입력합니다.
    --service ktx  →  KORAIL_ID / KORAIL_PW
    --service srt  →  SRT_ID    / SRT_PW
"""

import argparse
import getpass
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path


def _load_dotenv() -> None:
    """스크립트 폴더의 .env 를 읽어 환경변수가 비어있을 때만 채운다."""
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            os.environ.setdefault(key, val)
    except OSError:
        pass


_load_dotenv()

from telegram_alert import send_telegram
from train_service import (
    JustSoldOutError,
    MacroDetectedError,
    NoTrainsError,
    ServiceError,
    SessionExpiredError,
    build_service,
)
from win_focus import maximize_terminal

# 코레일 'MACRO ERROR' 감지 시 백오프 대기 범위(초)
MACRO_ERROR_BACKOFF = (60, 120)
# 세션 만료(P058) 예방을 위한 주기적 재로그인 간격(초)
RELOGIN_INTERVAL = 5 * 60


SEAT_LABEL = {"general": "일반석", "special": "특실"}


def parse_args():
    p = argparse.ArgumentParser(
        description="KTX(코레일) / SRT 취소표 자동 예약 매크로",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument(
        "--service",
        choices=["ktx", "srt"],
        default="ktx",
        help="ktx=코레일(KTX/새마을/무궁화 등), srt=SR",
    )
    p.add_argument("--month", type=int, required=True, help="출발 월 (1-12)")
    p.add_argument("--day", type=int, required=True, help="출발 일 (1-31)")
    p.add_argument("--hour", type=int, required=True, help="출발 시 (0-23)")
    p.add_argument("--minute", type=int, required=True, help="출발 분 (0-59)")
    p.add_argument("--dep", required=True, help="출발지 (예: 서울 / 수서)")
    p.add_argument("--arr", required=True, help="도착지 (예: 부산)")
    p.add_argument(
        "--seat",
        choices=["general", "special"],
        default="general",
        help="general=일반석, special=특실",
    )
    p.add_argument("--adults", type=int, default=1, help="성인 인원")
    p.add_argument(
        "--year",
        type=int,
        default=None,
        help="연도 (미지정 시 가장 가까운 미래로 자동 설정)",
    )
    p.add_argument(
        "--interval",
        type=float,
        default=8.0,
        help="폴링 간격(초). 실제 대기시간은 ±30%% 지터가 적용됨. "
             "너무 짧으면 매크로로 차단됨 (권장 6~15초)",
    )
    p.add_argument(
        "--train-type",
        default="KTX",
        choices=["KTX", "KTX_SANCHEON", "ITX_SAEMAEUL", "SAEMAEUL", "MUGUNGHWA", "ALL"],
        help="열차 종류 (--service ktx 일 때만 적용. SRT 는 단일 운영사라 무시됨)",
    )
    p.add_argument(
        "--allow-later",
        action="store_true",
        help="지정 시각 이후의 다른 열차도 예약 시도",
    )
    p.add_argument(
        "--window-min",
        type=int,
        default=0,
        help="--allow-later 사용 시 최대 +N 분 이내 열차만 시도 (0=제한 없음)",
    )
    return p.parse_args()


def resolve_year(month: int, day: int, hint: int | None) -> int:
    if hint is not None:
        return hint
    today = datetime.now()
    try:
        target = datetime(today.year, month, day)
    except ValueError:
        return today.year
    return today.year if target.date() >= today.date() else today.year + 1


def get_credentials(service_name: str) -> tuple[str, str]:
    """서비스에 맞는 ID/PW 환경변수를 읽고, 없으면 프롬프트."""
    if service_name == "srt":
        id_var, pw_var, label = "SRT_ID", "SRT_PW", "SRT"
    else:
        id_var, pw_var, label = "KORAIL_ID", "KORAIL_PW", "Korail"
    user_id = os.environ.get(id_var) or input(f"{label} ID: ").strip()
    password = os.environ.get(pw_var) or getpass.getpass(f"{label} Password: ")
    return user_id, password


def main() -> int:
    args = parse_args()

    service = build_service(args.service)
    user_id, password = get_credentials(args.service)

    year = resolve_year(args.month, args.day, args.year)
    date_str = f"{year:04d}{args.month:02d}{args.day:02d}"
    time_str = f"{args.hour:02d}{args.minute:02d}00"
    target_dt = datetime(year, args.month, args.day, args.hour, args.minute)

    print(f"[*] {service.NAME} 로그인 중: {user_id}")
    service.login(user_id, password)

    train_filter_note = (
        f"{args.train_type}" if args.service == "ktx" else "(SRT 단일)"
    )
    print(
        "[*] 조건: "
        f"{args.dep} → {args.arr} | "
        f"{target_dt:%Y-%m-%d %H:%M} | "
        f"{train_filter_note} | {SEAT_LABEL[args.seat]} | 성인 {args.adults}명"
    )
    print(f"[*] 폴링 간격: {args.interval}s — Ctrl+C 로 중단")

    attempt = 0
    last_login_at = time.monotonic()
    consecutive_session_errs = 0
    cycle_had_session_err = False
    while True:
        attempt += 1
        cycle_had_session_err = False

        # 세션 만료 예방 — 일정 시간마다 미리 재로그인
        if time.monotonic() - last_login_at >= RELOGIN_INTERVAL:
            try:
                print(f"[{attempt}] 세션 갱신 (예방적 재로그인)")
                service.relogin(user_id, password)
                last_login_at = time.monotonic()
            except Exception as e:
                print(f"    예방적 재로그인 실패: {e}")

        try:
            trains = service.search(
                args.dep,
                args.arr,
                date_str,
                time_str,
                args.train_type,
                args.adults,
                args.seat,
            )

            candidates = []
            for t in trains:
                if t.dep_time == time_str:
                    candidates.append(t)
                    continue
                if not args.allow_later:
                    continue
                if args.window_min <= 0:
                    candidates.append(t)
                else:
                    try:
                        t_dt = datetime.strptime(
                            f"{t.dep_date}{t.dep_time}", "%Y%m%d%H%M%S"
                        )
                    except (AttributeError, ValueError):
                        continue
                    delta_min = (t_dt - target_dt).total_seconds() / 60
                    if 0 <= delta_min <= args.window_min:
                        candidates.append(t)

            if not candidates:
                print(f"[{attempt}] 조건 일치 열차 없음 — {args.interval}s 후 재시도")
            else:
                reserved = False
                for tr in candidates:
                    label = tr.label
                    if not tr.has_requested_seat:
                        print(f"[{attempt}] 매진 ({SEAT_LABEL[args.seat]}): {label}")
                        continue
                    rsv = None
                    for retry in range(2):
                        try:
                            rsv = service.reserve(tr, args.adults, args.seat)
                            break
                        except JustSoldOutError:
                            print(f"[{attempt}] 직전 매진: {label}")
                            break
                        except SessionExpiredError:
                            # 즉시 그 자리에서 재로그인 후 같은 열차 재시도
                            # (다음 cycle 까지 기다리면 자리가 사라짐)
                            cycle_had_session_err = True
                            print(
                                f"[{attempt}] 예약 중 세션 만료 — "
                                f"즉시 재로그인 후 재시도 ({label})"
                            )
                            if retry > 0:
                                print(
                                    f"    재로그인 후에도 세션 만료 — "
                                    f"계정 차단 의심, 후보 스킵"
                                )
                                break
                            try:
                                service.relogin(user_id, password)
                                last_login_at = time.monotonic()
                            except Exception as e:
                                print(f"    재로그인 실패: {e}")
                                break
                            continue  # retry reserve
                        except ServiceError as e:
                            print(f"[{attempt}] 예약 실패 ({label}): {e}")
                            break
                    if rsv is None:
                        continue
                    # 서버 측 실제 예약 여부 검증
                    rsv_id = service.get_rsv_id(rsv)
                    verified = False
                    server_list = []
                    try:
                        server_list = service.list_reservations()
                        for s in server_list:
                            sid = service.get_rsv_id(s)
                            if sid and rsv_id and str(sid) == str(rsv_id):
                                verified = True
                                break
                    except Exception as e:
                        print(f"[!] 서버 예약목록 조회 실패: {e}")

                    banner = "*" * 70
                    print()
                    print(banner)
                    if verified:
                        print(f"  [!!!] 예약 성공 (서버 확인됨): {label}")
                    else:
                        print(f"  [!?!] 예약 응답은 받았으나 서버 예약목록에서 확인 안됨")
                        print(f"        → anti-macro 위장응답 가능성 또는 즉시 만료")
                        print(f"        예약번호: {rsv_id}")
                        print(f"        서버 예약 수: {len(server_list)}")
                    print(f"  [!!!] {SEAT_LABEL[args.seat]} {args.adults}명")
                    print(banner)
                    print(rsv)
                    print(banner)
                    print(f"  >> 지금 즉시 {service.NAME} 앱/홈에서 결제하세요.")
                    print("  >> 결제 마감(보통 10~20분) 지나면 좌석이 풀립니다.")
                    print(banner)
                    maximize_terminal()

                    # 텔레그램 알림 (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 가 .env 에 있을 때만)
                    status_emoji = "✅" if verified else "⚠️"
                    status_text = (
                        "예약 성공 (서버 확인됨)"
                        if verified
                        else "예약 응답 받음 (서버 확인 실패)"
                    )
                    tg_msg = (
                        f"{status_emoji} *{service.NAME} 매크로 - {status_text}*\n\n"
                        f"*열차*: {label}\n"
                        f"*좌석*: {SEAT_LABEL[args.seat]} {args.adults}명\n"
                        f"*경로*: {args.dep} → {args.arr}\n"
                        f"*출발*: {target_dt:%Y-%m-%d %H:%M}\n\n"
                        f"```\n{rsv}\n```\n\n"
                        f"⏰ *지금 즉시 {service.NAME} 앱/홈에서 결제 진행하세요.*"
                    )
                    if send_telegram(tg_msg):
                        print("[*] 텔레그램 알림 전송됨")
                    elif os.environ.get("TELEGRAM_BOT_TOKEN"):
                        print("[!] 텔레그램 알림 전송 실패")

                    if not verified:
                        # 서버에서 확인 안되면 매크로를 멈추지 말고 다시 사이클 돌게 두면
                        # 가짜 성공으로 사용자가 헷갈릴 수 있으므로 일단 멈춤
                        print("[!] 검증 실패 — 매크로 일단 종료. "
                              "장바구니 확인 후 필요 시 재시작하세요.")
                    reserved = True
                    return 0
                if not reserved:
                    pass  # 모두 매진 — 아래 sleep 으로 재시도

        except NoTrainsError:
            print(f"[{attempt}] 검색 결과 없음 — 재시도")
        except SessionExpiredError:
            cycle_had_session_err = True
            print(f"[{attempt}] 검색 중 세션 만료 — 재로그인")
            try:
                service.relogin(user_id, password)
                last_login_at = time.monotonic()
            except Exception as e:
                print(f"    재로그인 실패: {e}")
        except MacroDetectedError as e:
            backoff = random.uniform(*MACRO_ERROR_BACKOFF)
            print(f"[{attempt}] 매크로 탐지 감지 ({e}) — {backoff:.1f}s 대기 후 재로그인")
            time.sleep(backoff)
            try:
                service.relogin(user_id, password)
                last_login_at = time.monotonic()
            except Exception as e2:
                print(f"    재로그인 실패: {e2}")
            continue
        except ServiceError as e:
            print(f"[{attempt}] {service.NAME} 오류: {e}")
        except Exception as e:
            print(f"[{attempt}] 예외: {type(e).__name__}: {e}")

        # cycle 안에서 세션 만료가 한 번이라도 났으면 누적 카운터 증가, 아니면 리셋
        if cycle_had_session_err:
            consecutive_session_errs += 1
            if consecutive_session_errs >= 3:
                cooldown = min(60 * 5 * consecutive_session_errs, 60 * 30)
                print(
                    f"    연속 {consecutive_session_errs} cycle 세션 만료 — "
                    f"{cooldown // 60}분 쿨다운 (계정 차단 회피)"
                )
                time.sleep(cooldown)
                continue
        else:
            consecutive_session_errs = 0

        # 일정한 간격은 패턴으로 잡히므로 ±30% 지터를 더한다
        sleep_s = args.interval * random.uniform(0.7, 1.3)
        time.sleep(sleep_s)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[*] 사용자 중단")
        sys.exit(130)
