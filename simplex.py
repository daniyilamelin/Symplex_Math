import re
from fractions import Fraction


class InputError(ValueError):
    """Некоректний ввід користувача (текст помилки показується як є)."""


NUM = r"\d+(?:\.\d+)?"
VAR = r"[a-z]\d*"                      # x, y, x1, x2 ...
TERM = re.compile(rf"([+-]?)({NUM})?({VAR})")
FULL = re.compile(rf"[+-]?(?:{NUM})?{VAR}(?:[+-](?:{NUM})?{VAR})*")

FLIP = {"≤": "≥", "≥": "≤", "=": "="}


def _clean(text):
    return (text.replace(" ", "").replace(",", ".").replace("−", "-")
            .replace("–", "-").lower())


def _is_w(name):
    return re.fullmatch(r"w\d+", name) is not None


def parse_expr(text):
    """'2x1-x2+3z' -> (['x1','x2','z'], [2, -1, 3]). Коефіцієнт без числа = 1."""
    s = _clean(text)
    if "=" in s:                       # дозволяємо 'F=2x+5y'
        s = s.split("=", 1)[1]
    if not s or not FULL.fullmatch(s):
        raise InputError(f"Не можу розібрати вираз «{text}». Приклад: 2x+5y або -x1+3x2")
    coefs = {}
    for sign, num, var in TERM.findall(s):
        value = Fraction(num) if num else Fraction(1)
        if sign == "-":
            value = -value
        coefs[var] = coefs.get(var, 0) + value
    return list(coefs.keys()), list(coefs.values())


def parse_constraint(text, names):
    """'x+2y<=8' -> ([1, 2], '≤', 8). Підтримуються ≤, ≥ та =."""
    s = _clean(text)
    for a, b in (("<=", "≤"), ("=<", "≤"), (">=", "≥"), ("=>", "≥")):
        s = s.replace(a, b)
    s = s.replace("<", "≤").replace(">", "≥")
    ops = [ch for ch in s if ch in "≤≥="]
    if len(ops) != 1:
        raise InputError(f"«{text}»: потрібен рівно один знак ≤, ≥ або =.")
    op = ops[0]
    left, right = s.split(op)
    try:
        rhs = Fraction(right)
    except (ValueError, ZeroDivisionError):
        raise InputError(f"«{text}»: права частина має бути числом.")
    vars_, coefs = parse_expr(left)
    unknown = [v for v in vars_ if v not in names]
    if unknown:
        raise InputError(f"«{text}»: змінної {unknown[0]} немає в цільовій функції.")
    row = dict(zip(vars_, coefs))
    return [row.get(v, Fraction(0)) for v in names], op, rhs


# ---------- форматування ----------

def fmt(v):
    return f"{float(v):.2f}"


def _num(v):
    v = Fraction(v)
    return str(v.numerator) if v.denominator == 1 else f"{float(v):g}"


def _lin(items):
    out = ""
    for coef, name in items:
        coef = Fraction(coef)
        if coef == 0:
            continue
        mag = "" if abs(coef) == 1 else _num(abs(coef))
        if not out:
            out = ("−" if coef < 0 else "") + mag + name
        else:
            out += (" − " if coef < 0 else " + ") + mag + name
    return out or "0"


def render(top, left, table, w=9):
    lines = ["".join(f"{h:>{w}}" for h in ["Б"] + top)]
    for name, row in zip(left, table):
        lines.append(f"{name:>{w}}" + "".join(f"{fmt(v):>{w}}" for v in row))
    return "\n".join(lines)


def _to(t):
    return [[Fraction(v) for v in r] for r in t]


def _from(t):
    return [[str(v) for v in r] for r in t]


# ---------- побудова задачі ----------

def init_state(objective, constraints, mode="max"):
    """Створює стан задачі (усе зберігається рядками, тож його можна класти в FSM/Redis).

    Якщо всі обмеження після нормалізації мають вигляд ≤ з b ≥ 0, це звичайний симплекс-метод.
    Інакше будується допоміжна задача (метод штучного базису), phase = 1.
    """
    names, c = parse_expr(objective)
    for v in names:
        if re.fullmatch(r"[tw]\d+", v):
            raise InputError(f"Змінна «{v}» не підходить: імена виду t1, w1 "
                             "зарезервовані для допоміжних змінних.")
    if not constraints:
        raise InputError("Потрібне хоча б одне обмеження.")
    sign = 1 if mode == "max" else -1          # min f  ==  max (-f)

    # нормалізація: права частина ≥ 0, а «≥ 0» переводимо в «≤ 0», щоб не вводити зайву w
    cons = []
    for text in constraints:
        coefs, op, rhs = parse_constraint(text, names)
        if rhs < 0:
            coefs = [-a for a in coefs]
            rhs = -rhs
            op = FLIP[op]
        if op == "≥" and rhs == 0:
            coefs = [-a for a in coefs]
            op = "≤"
        cons.append((coefs, op, rhs))

    ge_cols = [f"t{k + 1}" for k, (_, op, _) in enumerate(cons) if op == "≥"]
    rows, left, eqs = [], [], []
    all_t, all_w = [], []
    for k, (coefs, op, rhs) in enumerate(cons):
        tk = f"t{k + 1}"
        terms = list(zip(coefs, names))
        extra = [Fraction(0)] * len(ge_cols)
        if op == "≤":                          # a·x + t = b  ->  t = b - a·x
            left.append(tk)
            all_t.append(tk)
            terms.append((1, tk))
        else:                                  # додаємо допоміжну w
            wk = f"w{len(all_w) + 1}"
            left.append(wk)
            all_w.append(wk)
            if op == "≥":                      # a·x - t + w = b  ->  w = b - a·x + t
                extra[ge_cols.index(tk)] = Fraction(-1)
                all_t.append(tk)
                terms.append((-1, tk))
            terms.append((1, wk))
        rows.append(coefs + extra + [rhs])
        eqs.append(f"{_lin(terms)} = {_num(rhs)}")

    top = names + ge_cols + ["1"]
    obj = [sign * ci for ci in c]              # коефіцієнти цілі у вигляді max
    canon = []
    if all_w:
        # допоміжна задача: min Σw  ==  max(-Σw); рядок F = -(сума рядків w)
        frow = [-sum(r[j] for r, nm in zip(rows, left) if _is_w(nm))
                for j in range(len(top))]
        phase = 1
        canon = (["Канонічна форма:",
                  f"F = {_lin(zip(c, names))} → {mode}"]
                 + eqs
                 + [f"Допоміжна задача: {'-'.join([''] + all_w)} → max",
                       "Порядок змінних: " + ", ".join(names + all_t + all_w)])
    else:
        frow = [-v for v in obj] + [Fraction(0)] * (len(ge_cols) + 1)
        phase = 2

    return {
        "names": names, "obj": [str(v) for v in obj], "sign": sign,
        "top": top,
        "left": left + ["F"],
        "table": _from(rows + [frow]),
        "iter": 0,
        "phase": phase,             # 1 = допоміжна задача, 2 = основна
        "status": "running",        # running / optimal / unbounded / infeasible
        "canon": canon,
        "aux": None,
    }


def canon_text(st):
    return "\n".join(st.get("canon") or [])


def render_state(st):
    table = _to(st["table"])
    if st["sign"] == -1 and st.get("phase", 2) != 1:   # min: рядок F показуємо зі знаком справжньої f
        table[-1] = [-v for v in table[-1]]
    return render(st["top"], st["left"], table)


def _pivot(st, row, col):
    """Перерахунок таблиці навколо елемента (row, col) та обмін підписів. Повертає s."""
    table = _to(st["table"])
    old = [r[:] for r in table]
    s = old[row][col]
    for i in range(len(table)):
        for j in range(len(table[0])):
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


def _finish_phase1(st):
    """Допоміжна задача оптимальна: перевіряємо F = 0, викреслюємо w та будуємо рядок F основної задачі."""
    table = _to(st["table"])
    if table[-1][-1] != 0:
        st["status"] = "infeasible"
        st["aux"] = str(table[-1][-1])
        return None

    notes = []
    # якщо якась w лишилась у базисі (значення 0), виводимо її в вільні змінні
    while True:
        r = next((i for i, nm in enumerate(st["left"][:-1]) if _is_w(nm)), None)
        if r is None:
            break
        table = _to(st["table"])
        c = next((j for j, nm in enumerate(st["top"][:-1])
                  if not _is_w(nm) and table[r][j] != 0), None)
        name = st["left"][r]
        if c is None:                          # рядок залежний від інших
            del table[r]
            del st["left"][r]
            st["table"] = _from(table)
            notes.append(f"рядок {name} зайвий (обмеження залежне), його викреслено")
        else:
            _pivot(st, r, c)
            notes.append(f"{name} виведено з базису додатковим кроком")

    # викреслюємо стовпці w та рядок F
    table = _to(st["table"])
    keep = [j for j, nm in enumerate(st["top"][:-1]) if not _is_w(nm)]
    dropped = [nm for nm in st["top"][:-1] if _is_w(nm)]
    st["top"] = [st["top"][j] for j in keep] + ["1"]
    body = [[row[j] for j in keep] + [row[-1]] for row in table[:-1]]

    # F основної задачі, виражена через вільні змінні
    obj = {nm: Fraction(v) for nm, v in zip(st["names"], st["obj"])}
    width = len(keep)
    frow = [Fraction(0)] * (width + 1)
    for j, nm in enumerate(st["top"][:-1]):
        if nm in obj:                          # вільна початкова змінна
            frow[j] -= obj[nm]
    for i, nm in enumerate(st["left"][:-1]):
        if nm in obj:                          # базисна початкова змінна: x = b - Σ a·y
            for j in range(width + 1):
                frow[j] += obj[nm] * body[i][j]
    st["table"] = _from(body + [frow])
    st["phase"] = 2

    title = (f"Допоміжна задача розв'язана (F = 0). Викреслюємо {', '.join(dropped)} та рядок F; "
             "новий рядок F обчислено для основної функції")
    if notes:
        title += " (" + "; ".join(notes) + ")"
    return title


def step(st):
    """Одна ітерація. Повертає заголовок кроку або None, якщо метод зупинився
    (тоді st['status'] = optimal / unbounded / infeasible)."""
    table = _to(st["table"])
    m = len(table) - 1

    last = table[-1][:-1]
    low = min(last) if last else Fraction(0)
    if low >= 0:                                # умова зупинки
        if st["phase"] == 1:
            return _finish_phase1(st)           # може дати None (infeasible) або перейти до фази 2
        st["status"] = "optimal"
        return None
    col = last.index(low)

    ratios = [(table[i][-1] / table[i][col], i)
              for i in range(m) if table[i][col] > 0]
    if not ratios:                              # необмежена функція
        st["status"] = "unbounded"
        return None
    _, row = min(ratios)

    s = _pivot(st, row, col)
    st["iter"] += 1
    suffix = " (допоміжна задача)" if st["phase"] == 1 else ""
    return (f"Ітерація {st['iter']}{suffix}: розв'язувальний елемент "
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
    m, n = len(table) - 1, len(table[0]) - 1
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
    res = {"status": st["status"], "solution": None, "value": None, "alt": None,
           "aux": st.get("aux")}
    if st["status"] == "optimal":
        table = _to(st["table"])
        res["solution"] = _solution(st)
        res["value"] = st["sign"] * table[-1][-1]
        res["alt"] = find_alternative(st)
    return res


def solve(objective, constraints, mode="max", max_iter=100):
    """Усе одразу: dict status, steps, solution, value."""
    st = init_state(objective, constraints, mode)
    first = "Початкова таблиця" + (" допоміжної задачі" if st["phase"] == 1 else "")
    steps = [(first, render_state(st))]
    while st["status"] == "running" and st["iter"] < max_iter:
        title = step(st)
        if title:
            steps.append((title, render_state(st)))
    res = get_result(st)
    if st["status"] == "running":
        res["status"] = "limit"
    res["steps"] = steps
    res["canon"] = canon_text(st)
    return res


def format_result(res):
    if res["status"] == "infeasible":
        return (f"Система обмежень несумісна: допоміжна задача закінчилась з F = {fmt(Fraction(res['aux']))} ≠ 0, "
                "тому допустимих планів немає.")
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
    k = int(input("Кількість обмежень: "))
    cons = [input(f"Обмеження {i + 1}: ") for i in range(k)]
    try:
        r = solve(obj, cons, mode)
    except InputError as e:
        print(e)
    else:
        if r["canon"]:
            print("\n" + r["canon"])
        for title, tbl in r["steps"]:
            print(f"\n{title}\n{tbl}")
        print("\n" + format_result(r))
