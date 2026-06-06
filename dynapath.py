"""코레일 'MACRO ERROR' 우회를 위한 DynaPath 토큰 패치.

carpedm20/korail2 PR #54 의 로직을 런타임 몽키패치 형태로 적용한다.
설치된 korail2 라이브러리를 수정하지 않고 Korail 인스턴스에만 패치를 입힌다.

사용:
    from korail2 import Korail
    from dynapath import patch_korail

    korail = Korail(user_id, pw, auto_login=False)
    patch_korail(korail)
    korail.login(user_id, pw)
"""

import base64
import os
import random
import secrets
import string
import time as _time
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad


DYNAPATH_PATHS = [
    "/classes/com.korail.mobile.certification.TicketReservation",
    "/classes/com.korail.mobile.nonMember.NonMemTicket",
    "/classes/com.korail.mobile.seatMovie.ScheduleView",
    "/classes/com.korail.mobile.seatMovie.ScheduleViewSpecial",
    "/classes/com.korail.mobile.trn.prcFare.do",
    "/classes/com.korail.mobile.login.Login",
]
LOGIN_PATH = "/classes/com.korail.mobile.login.Login"
SCHEDULE_PATH = "/classes/com.korail.mobile.seatMovie.ScheduleView"

NEW_USER_AGENT = (
    "Dalvik/2.1.0 (Linux; U; Android 13; SM-S928N Build/UP1A.231005.007)"
)
NEW_VERSION = "250601002"
SID_KEY = b"2485dd54d9deaa36"

# device_id 는 PR #54 하드코딩 값(558a4f02041657ea) 이 광범위하게 공유되어
# 코레일 차단 시그니처로 등록되었을 가능성이 높음. 사용자 머신마다 안정적인
# 랜덤 ID 를 만들어 재사용하면 자연스러운 단일 디바이스처럼 보임.
_DEVICE_ID_CACHE = Path.home() / ".korail_macro_device_id"


def _get_device_id() -> str:
    override = os.environ.get("KORAIL_DEVICE_ID")
    if override:
        return override
    if _DEVICE_ID_CACHE.exists():
        try:
            cached = _DEVICE_ID_CACHE.read_text().strip()
            if len(cached) == 16 and all(c in "0123456789abcdef" for c in cached):
                return cached
        except OSError:
            pass
    new_id = secrets.token_hex(8)  # 16-char hex, 안드로이드 ANDROID_ID 형식
    try:
        _DEVICE_ID_CACHE.write_text(new_id)
    except OSError:
        pass
    return new_id


DEVICE_ID = _get_device_id()


class DynaPathMasterEngine:
    """x-dynapath-m-token 생성기. PR #54 로직을 그대로 옮긴 것."""

    APP_ID = "com.korail.talk"
    AS_VALUE = "%5B38ff229cb34c7dda8e28220a2d750cce%5D"
    DEVICE_MODEL = "SM-S928N"
    OS_TYPE = "Android"
    SDK_VERSION = "v1"

    def __init__(self):
        self.TABLE = (
            "3FE9jgRD4KdCyuawklqGJYmvfMn15P7US8XbxeLQtWT6OicBAopINs2Vh0HZrz"
        )
        self.I8, self.I9, self.I10 = 161, 30, 2
        self.app_start_ts = str(int(_time.time() * 1000))

    def string2xA1s(self, data_str):
        result = []
        i = 0
        while i < len(data_str):
            cp = ord(data_str[i])
            i += 1
            if cp < 128:
                result.append(cp)
            elif cp < 2048:
                result.append(128 | ((cp >> 7) & 15))
                result.append(cp & 127)
            elif cp >= 262144:
                result.append(160)
                result.append((cp >> 14) & 127)
                result.append((cp >> 7) & 127)
                result.append(cp & 127)
            elif (63488 & cp) != 55296:
                result.append(((cp >> 14) & 15) | 144)
                result.append((cp >> 7) & 127)
                result.append(cp & 127)
        return result

    def make_key(self, key_str):
        big_int_add = 0
        for char in key_str:
            cp = ord(char)
            i9_bit = 32768
            for _ in range(16):
                if (i9_bit & cp) != 0:
                    break
                i9_bit >>= 1
            big_int_add = (big_int_add * (i9_bit << 1)) + cp
        return big_int_add

    def _internal_i(self, base_table, remainder, encode_size, current_sb):
        j8_count = 0
        for k in range(len(base_table)):
            char = base_table[k]
            if char not in current_sb:
                if j8_count == remainder:
                    return char
                j8_count += 1
        return " "

    def make_encode_table(self, num, encode_size, base_table):
        sb = ""
        temp_num = num
        for i in range(encode_size):
            j8_divisor = encode_size - i
            remainder = temp_num % j8_divisor
            char = self._internal_i(base_table, remainder, len(base_table), sb)
            sb += char
            temp_num //= j8_divisor
        return sb

    def encode_normal_be(self, data_str, table, i8=161, i9=30, i10=2):
        list_data = self.string2xA1s(data_str)
        sb, i_arr = [], [0] * (i10 + 1)
        idx, size = 0, len(list_data) % i10
        size2 = len(list_data) - size
        while idx < size2:
            val = 0
            for _ in range(i10):
                val = (val * i8) + list_data[idx]
                idx += 1
            for i in range(i10 + 1):
                i_arr[i] = val % i9
                val //= i9
            for i in range(i10, -1, -1):
                sb.append(table[i_arr[i]])
        if size > 0:
            val = 0
            for _ in range(size):
                val = (val * i8) + list_data[idx]
                idx += 1
            for i in range(size + 1):
                i_arr[i] = val % i9
                val //= i9
            while size >= 0:
                sb.append(table[i_arr[size]])
                size -= 1
        return "".join(sb)

    def generate_token(self, device_id, ts, rand):
        plaintext = (
            f"ai={self.APP_ID}&di={device_id}&as={self.AS_VALUE}&"
            f"su=false&dbg=false&emu=false&hk=false&it={self.app_start_ts}&"
            f"ts={ts}&rt=0&os=13&dm={self.DEVICE_MODEL}&"
            f"st={self.OS_TYPE}&sv={self.SDK_VERSION}"
        )
        dyn_key = f"v1+{rand}+{ts}"
        key_enc = self.encode_normal_be(
            dyn_key, self.TABLE, self.I8, self.I9, self.I10
        )
        big_key = self.make_key(dyn_key)
        custom_table = self.make_encode_table(big_key, self.I9, self.TABLE)
        body_enc = self.encode_normal_be(
            plaintext, custom_table, self.I8, self.I9, self.I10
        )
        return f"bEeEP{self.TABLE[len(key_enc)]}{key_enc}{body_enc}"


def _generate_sid(ts: int) -> str:
    plaintext = f"AD{ts}".encode("utf-8")
    cipher = AES.new(SID_KEY, AES.MODE_CBC, iv=SID_KEY)
    return base64.b64encode(cipher.encrypt(pad(plaintext, 16))).decode("utf-8") + "\n"


def patch_korail(korail) -> None:
    """Korail 인스턴스에 DynaPath 우회를 설치한다."""

    korail._version = NEW_VERSION
    korail._device_id = DEVICE_ID
    korail._sid_key = SID_KEY
    korail._engine = DynaPathMasterEngine()
    korail._session.headers.update({"User-Agent": NEW_USER_AGENT})

    sess = korail._session
    if getattr(sess, "_dynapath_patched", False):
        return
    original_request = sess.request

    def patched_request(method, url, **kwargs):
        if any(path in url for path in DYNAPATH_PATHS):
            ts = int(_time.time() * 1000)
            rand = "".join(
                random.choices(string.ascii_uppercase + string.digits, k=4)
            )
            token = korail._engine.generate_token(DEVICE_ID, ts, rand)
            headers = kwargs.pop("headers", None) or {}
            headers["x-dynapath-m-token"] = token
            kwargs["headers"] = headers

            # 로그인 요청에는 Sid 필드를 body 에 추가
            if LOGIN_PATH in url:
                data = kwargs.get("data")
                if isinstance(data, dict):
                    data["Sid"] = _generate_sid(ts)

            # search_train 은 GET → POST 로 변경됨
            if SCHEDULE_PATH in url and method.upper() == "GET":
                method = "POST"

        return original_request(method, url, **kwargs)

    sess.request = patched_request
    sess._dynapath_patched = True
