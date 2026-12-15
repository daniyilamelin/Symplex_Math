import re
from fractions import Fraction


class InputError(ValueError):
    """Некоректний ввід користувача (текст помилки показується як є)."""


TERM = re.compile(r"([+-]?)(\d+(?:\.\d+)?)?([a-z])")
FULL = re.compile(r"(?:[+-]?(?:\d+(?:\.\d+)?)?[a-z])+")


def _clean(text):
    return (text.replace(" ", "").replace(",", ".").replace("−", "-")
            .replace("–", "-").lower())


def parse_expr(text):
    """'2x-y+3z' -> (['x','y','z'], [2, -1, 3]). Коефіцієнт без числа = 1."""
    s = _clean(text)
    if "=" in s:                       # дозволяємо 'F=2x+5y'
        s = s.split("=", 1)[1]
    if not s or not FULL.fullmatch(s):
        raise InputError(f"Не можу розібрати вираз «{text}». Приклад: 2x+5y або -x+3y")
    coefs = {}
    for sign, num, var in TERM.findall(s):
        value = Fraction(num) if num else Fraction(1)
        if sign == "-":
            value = -value
        coefs[var] = coefs.get(var, 0) + value
    return list(coefs.keys()), list(coefs.values())


def parse_constraint(text, names):
    """'x+2y<=8' -> ([1, 2], 8) у порядку змінних names."""
    s = _clean(text).replace("<=", "≤")
    if any(ch in s for ch in "<>=≥"):
        if s.count("≤") != 1 or any(ch in s for ch in ">=≥<"):
            raise InputError(f"«{text}»: підтримуються лише обмеження виду ≤ (або <=).")
    if s.count("≤") != 1:
        raise InputError(f"«{text}»: потрібен рівно один знак ≤.")
    left, right = s.split("≤")
    try:
        rhs = Fraction(right)
    except (ValueError, ZeroDivisionError):
        raise InputError(f"«{text}»: права частина має бути числом.")
    if rhs < 0:
        raise InputError(f"«{text}»: права частина має бути ≥ 0.")
    vars_, coefs = parse_expr(left)
    unknown = [v for v in vars_ if v not in names]
    if unknown:
        raise InputError(f"«{text}»: змінної {unknown[0]} немає в цільовій функції.")
    row = dict(zip(vars_, coefs))
    return [row.get(v, Fraction(0)) for v in names], rhs


def fmt(v):
    return f"{float(v):.2f}"


def render(top, left, table, w=9):
    lines = ["".join(f"{h:>{w}}" for h in ["Б"] + top)]
    for name, row in zip(left, table):
        lines.append(f"{name:>{w}}" + "".join(f"{fmt(v):>{w}}" for v in row))
    return "\n".join(lines)


def _to(t):
    return [[Fraction(v) for v in r] for r in t]


def _from(t):
    return [[str(v) for v in r] for r in t]


def init_state(objective, constraints, mode="max"):
    """Створює стан задачі (усе зберігається рядками, тож його можна класти в FSM/Redis)."""
    names, c = parse_expr(objective)
    if not constraints:
        raise InputError("Потрібна хоча б одна нерівність.")
    m = len(constraints)

    table = []
    for text in constraints:
        coefs, rhs = parse_constraint(text, names)
        table.append(coefs + [rhs])

    sign = 1 if mode == "max" else -1          # min f  ==  max (-f)
    table.append([-sign * ci for ci in c] + [Fraction(0)])

    return {
        "names": names, "n": len(names), "m": m, "sign": sign,
        "top": names + ["1"],
        "left": [f"t{k + 1}" for k in range(m)] + ["F"],
        "table": _from(table),
        "iter": 0,
        "status": "running",        # running / optimal / unbounded
    }


def render_state(st):
    table = _to(st["table"])
    if st["sign"] == -1:                       # min: рядок F показуємо зі знаком справжньої f
        table[-1] = [-v for v in table[-1]]
    return render(st["top"], st["left"], table)


def _pivot(st, row, col):
    """Перерахунок таблиці навколо елемента (row, col) та обмін підписів. Повертає s."""
    table = _to(st["table"])
    n, m = st["n"], st["m"]
    s = table[row][col]
    old = [r[:] for r in table]
    for i in range(m + 1):
        for j in range(n + 1):
            if i == row and j == col:
                table[i][j] = 1 / s
            elif i == row:
                table[i][j] = old[row][j] / s
            elif j == col:
                table[i][j] = -old[i][col] / s
            else:
                table[i][j] = (old[i][j] * s - old[i][col] * old[row][j]) / s
    st["left"][row], st["top"][col] = st["top"][col], st["left"][row]  # обмін підписів
    st["table"] = _from(table)
    return s


def step(st):
    """Одна ітерація. Повертає заголовок кроку або None, якщо метод зупинився
    (тоді st['status'] = optimal або unbounded)."""
    table = _to(st["table"])
    n, m = st["n"], st["m"]

    last = table[-1][:-1]
    low = min(last)
    if low >= 0:                                # умова зупинки
        st["status"] = "optimal"
        return None
    col = last.index(low)

    ratios = [(table[i][-1] / table[i][col], i)
              for i in range(m) if table[i][col] > 0]
    if not ratios:                              # необмежена функція
        st["status"] = "unbounded"
        return None
    _, row = min(ratios)
    s = table[row][col]

    s = _pivot(st, row, col)
    st["iter"] += 1
    return (f"Ітерація {st['iter']}: розв'язувальний елемент "
            f"({st['left'][row]} ↔ {st['top'][col]}) = {fmt(s)}")


def _solution(st):
    """Значення змінних з таблиці: зліва в таблиці це права частина рядка, зверху це 0."""
    table = _to(st["table"])
    return {name: (table[st["left"].index(name)][-1] if name in st["left"] else Fraction(0))
            for name in st["names"]}


def find_alternative(st):
    """Оптимум є, але в рядку F стоїть 0 у небазисній змінній: розв'язків нескінченно багато.
    Повертає {'kind': 'vertex', 'solution': ...} (ще одна вершина), {'kind': 'ray'} або None."""
    table = _to(st["table"])
    m, n = st["m"], st["n"]
    base = _solution(st)
    for col in range(n):
        if table[-1][col] != 0:
            continue
        ratios = [(table[i][-1] / table[i][col], i)
                  for i in range(m) if table[i][col] > 0]
        if not ratios:
            return {"kind": "ray"}
        _, row = min(ratios)
        cp = {**st, "top": st["top"][:], "left": st["left"][:],
              "table": [r[:] for r in st["table"]]}
        _pivot(cp, row, col)
        other = _solution(cp)
        if other != base:
            return {"kind": "vertex", "solution": other}
    return None


def get_result(st):
    res = {"status": st["status"], "solution": None, "value": None, "alt": None}
    if st["status"] == "optimal":
        table = _to(st["table"])
        res["solution"] = _solution(st)
        res["value"] = st["sign"] * table[-1][-1]
        res["alt"] = find_alternative(st)
    return res


def solve(objective, constraints, mode="max", max_iter=100):
    """Усе одразу: dict status, steps, solution, value."""
    st = init_state(objective, constraints, mode)
    steps = [("Початкова таблиця", render_state(st))]
    while st["status"] == "running" and st["iter"] < max_iter:
        title = step(st)
        if title:
            steps.append((title, render_state(st)))
    res = get_result(st)
    if st["status"] == "running":
        res["status"] = "limit"
    res["steps"] = steps
    return res


def format_result(res):
    if res["status"] == "unbounded":
        return "Функція необмежена: розв'язку немає."
    if res["status"] == "limit":
        return "Перевищено ліміт ітерацій."
    parts = [f"{k} = {fmt(v)}" for k, v in res["solution"].items()]
    text = "Опорний план: " + ", ".join(parts) + f"\nF = {fmt(res['value'])}"
    alt = res.get("alt")
    if alt and alt["kind"] == "vertex":
        other = ", ".join(f"{k} = {fmt(v)}" for k, v in alt["solution"].items())
        text += ("\n\nУвага: в рядку F є нуль у небазисній змінній, тому розв'язків "
                 f"нескінченно багато.\nЩе один оптимальний план: {other}\n"
                 "Усі точки відрізка між цими двома планами теж дають таке саме F.")
    elif alt and alt["kind"] == "ray":
        text += ("\n\nУвага: в рядку F є нуль у небазисній змінній, тому розв'язків "
                 "нескінченно багато (множина оптимальних планів необмежена).")
    return text


if __name__ == "__main__":
    obj = input("Введіть цільову функцію: ")
    mode = "min" if input("max чи min? ").strip().lower() == "min" else "max"
    k = int(input("Кількість нерівностей: "))
    cons = [input(f"Нерівність {i + 1}: ") for i in range(k)]
    try:
        r = solve(obj, cons, mode)
    except InputError as e:
        print(e)
    else:
        for title, tbl in r["steps"]:
            print(f"\n{title}\n{tbl}")
        print("\n" + format_result(r))