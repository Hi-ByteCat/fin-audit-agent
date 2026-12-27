"""人民币金额大写。"""
DIGITS = "零壹贰叁肆伍陆柒捌玖"
UNITS = ["", "拾", "佰", "仟"]
BIG = ["", "万", "亿"]


def _four(n: int) -> str:
    s, zero = "", False
    for i in range(3, -1, -1):
        d = n // 10 ** i % 10
        if d == 0:
            zero = bool(s)
        else:
            if zero:
                s += "零"
                zero = False
            s += DIGITS[d] + UNITS[i]
    return s


def yuan_upper(x: float) -> str:
    cents = int(round(x * 100))
    yuan, rem = divmod(cents, 100)
    jiao, fen = divmod(rem, 10)
    groups = []
    n = yuan
    while n:
        groups.append(n % 10000)
        n //= 10000
    res, need_zero = "", False
    for idx in range(len(groups) - 1, -1, -1):
        g = groups[idx]
        if g == 0:
            need_zero = bool(res)
            continue
        if res and (need_zero or g < 1000):
            res += "零"
        res += _four(g) + BIG[idx]
        need_zero = False
    res = (res or "零") + "圆"
    if jiao == 0 and fen == 0:
        return res + "整"
    if jiao:
        res += DIGITS[jiao] + "角"
    elif yuan:
        res += "零"
    if fen:
        res += DIGITS[fen] + "分"
    return res
