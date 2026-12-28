"""虚构企业的主数据：部门、员工、预算。"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from finaudit.standards import load_standards

from .catalog import BASE_CITIES, BUDGET_SUBJECTS, DEPARTMENTS, GIVEN, SURNAMES, TIGHT_BUDGETS, TITLES


@dataclass
class Employee:
    id: int
    emp_no: str
    name: str
    grade: int
    title: str
    dept: str
    cost_center: str
    base_city: str


@dataclass
class World:
    std: dict
    employees: list[Employee]
    budgets: dict  # (成本中心, 科目) -> 可用余额
    registry: dict = field(default_factory=dict)           # 发票号 -> 查验记录（历史单据）
    history_invoice_nos: set = field(default_factory=set)  # 已经报销过的发票号

    def __post_init__(self):
        self._by_no = {e.emp_no: e for e in self.employees}
        self._by_name = {e.name: e for e in self.employees}

    @property
    def company(self) -> dict:
        return self.std["company"]

    def emp(self, emp_no: str) -> Employee:
        return self._by_no[emp_no]

    def emp_by_name(self, name: str) -> Employee | None:
        return self._by_name.get(name)

    def dept_head(self, dept: str) -> Employee:
        return next(e for e in self.employees if e.dept == dept and e.grade == 4)

    def executives(self) -> list[Employee]:
        return [e for e in self.employees if e.grade == 5]

    def tier(self, city: str) -> int:
        return self.std["city_tier"][city]


def _unique_names(rng: random.Random, n: int) -> list[str]:
    names: set[str] = set()
    while len(names) < n:
        given = rng.choice(GIVEN) + (rng.choice(GIVEN) if rng.random() < 0.7 else "")
        names.add(rng.choice(SURNAMES) + given)
    out = sorted(names)  # 先排序：set 的遍历顺序随字符串哈希种子变化，每次运行都不同
    rng.shuffle(out)
    return out


def build_world(rng: random.Random, n_employees: int = 200) -> World:
    std = load_standards()
    names = _unique_names(rng, n_employees)
    employees: list[Employee] = []

    def add(name, grade, dept, cc):
        city = rng.choices([c for c, _ in BASE_CITIES], [w for _, w in BASE_CITIES])[0]
        if grade >= 4:
            city = "北京"
        employees.append(Employee(len(employees) + 1, f"E{len(employees) + 1:04d}", name, grade,
                                  rng.choice(TITLES[grade]), dept, cc, city))

    it = iter(names)
    add(next(it), 5, "总经理办公室", "CC00")
    employees[-1].title = "总经理"
    for _ in range(3):
        add(next(it), 5, "总经理办公室", "CC00")
    others = DEPARTMENTS[1:]
    for dept, cc in others:
        add(next(it), 4, dept, cc)
    for name in it:
        dept, cc = rng.choice(others)
        grade = rng.choices([1, 2, 3], [0.62, 0.23, 0.15])[0]
        add(name, grade, dept, cc)

    budgets = {}
    for _, cc in DEPARTMENTS:
        for subject, amount in BUDGET_SUBJECTS.items():
            budgets[(cc, subject)] = float(TIGHT_BUDGETS.get((cc, subject), amount))
    return World(std=std, employees=employees, budgets=budgets)
