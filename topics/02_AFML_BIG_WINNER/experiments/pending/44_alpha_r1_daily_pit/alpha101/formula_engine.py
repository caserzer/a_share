"""Evaluate the mathematical expression language in Appendix A of Kakushadze."""
import math
import re

import numpy as np
import pandas as pd
from lark import Lark, Transformer

GRAMMAR = r"""
?start: conditional
?conditional: logic | logic "?" conditional ":" conditional -> choose
?logic: compare | logic "||" compare -> either
?compare: sum | sum "<" sum -> lt | sum ">" sum -> gt | sum "==" sum -> eq
?sum: product | sum "+" product -> add | sum "-" product -> sub
?product: power | product "*" power -> mul | product "/" power -> div
?power: unary | unary "^" power -> pow
?unary: atom | "-" unary -> neg
?atom: NAME "(" conditional ("," conditional)* ")" -> call | NAME -> field | NUMBER -> number | "(" conditional ")"
NAME: /[a-zA-Z_][a-zA-Z0-9_.]*/
NUMBER: /([0-9]+(\.[0-9]*)?|\.[0-9]+)/
%import common.WS
%ignore WS
"""
PARSER = Lark(GRAMMAR, parser="lalr")


class Tree(Transformer):
    def field(self, args):
        return ("field", str(args[0]).lower())

    def number(self, args):
        return float(args[0])

    def call(self, args):
        return (str(args[0]).lower(), *args[1:])

    def __default__(self, name, args, meta):
        return (str(name), *args)


def compile_formula(src):
    return Tree().transform(PARSER.parse(src))


def rolling(frame, window):
    return frame.rolling(math.floor(window), min_periods=math.floor(window))


def safe_compare(op, a, b):
    return op(a, b).astype(float).where(np.isfinite(a) & np.isfinite(b))


def demeaning(frame, codes):
    values, groups = frame.to_numpy(), codes.to_numpy()
    out = np.full(values.shape, np.nan)
    for i in range(len(values)):
        row, group = values[i], groups[i]
        valid = (group >= 0) & np.isfinite(row)
        if valid.any():
            labels = group[valid]
            mean = np.bincount(labels, weights=row[valid]) / np.bincount(labels).clip(1)
            out[i, valid] = row[valid] - mean[labels]
    return pd.DataFrame(out, index=frame.index, columns=frame.columns)


class Engine:
    def __init__(self, fields, member):
        self.fields = fields
        self.member = member

    def field(self, key):
        if re.fullmatch("adv[0-9]+", key):
            return rolling(self.fields["money"], int(key[3:])).mean()
        return self.fields[key]

    def eval(self, formula):
        def evaluate(expr):
            if isinstance(expr, float):
                return expr
            fn, *children = expr
            if fn == "field":
                return self.field(children[0])
            v = [evaluate(x) for x in children]
            a = v[0]
            if fn == "rank":
                return a.where(self.member).rank(axis=1, method="average", pct=True)
            if fn == "scale":
                x = a.where(self.member)
                return x.div(x.abs().sum(axis=1).replace(0, np.nan), axis=0)
            if fn == "indneutralize":
                return demeaning(a.where(self.member), v[1])
            if fn in ("correlation", "covariance"):
                w = rolling(a, v[2])
                b = v[1]
                if fn == "covariance":
                    return w.cov(b, pairwise=False)
                # Constant windows sometimes produce finite near-1 correlations
                # from floating cancellation. Explicit range test leaves these undefined.
                nonconstant = (w.max() > w.min()) & (rolling(b, v[2]).max() > rolling(b, v[2]).min())
                return w.corr(b, pairwise=False).where(nonconstant).clip(-1, 1)
            if fn in ("min", "max") and isinstance(v[1], pd.DataFrame):
                return (np.minimum if fn == "min" else np.maximum)(a, v[1])
            if fn in ("sum", "ts_min", "ts_max", "ts_rank", "stddev", "min", "max"):
                w = rolling(a, v[1])
                if fn == "ts_rank":
                    return w.rank(pct=True)
                return getattr(w, {"ts_min": "min", "ts_max": "max", "stddev": "std"}.get(fn, fn))()
            if fn in ("ts_argmax", "ts_argmin", "decay_linear", "product"):
                width = math.floor(v[1])
                values = a.to_numpy()
                windows = np.lib.stride_tricks.sliding_window_view(values, width, axis=0)
                if fn.startswith("ts_arg"):
                    op = np.argmax if fn == "ts_argmax" else np.argmin
                    # Oldest observation is 1; ties resolve to the earliest day.
                    out = np.where(np.isfinite(windows).all(axis=2), op(windows, axis=2) + 1., np.nan)
                elif fn == "product":
                    out = windows.prod(axis=2)
                else:
                    weights = np.arange(1, width + 1, dtype=float)
                    out = np.einsum("ijk,k->ij", windows, weights / weights.sum(), optimize=False)
                result = np.full(values.shape, np.nan)
                result[width - 1:] = out
                return pd.DataFrame(result, index=a.index, columns=a.columns)
            if fn == "delay":
                return a.shift(math.floor(v[1]))
            if fn == "delta":
                return a.diff(math.floor(v[1]))
            if fn in ("lt", "gt", "eq", "either"):
                op = {"lt":np.less, "gt":np.greater, "eq":np.equal, "either":np.logical_or}[fn]
                return safe_compare(op, a, v[1])
            if fn == "choose":
                return pd.DataFrame(np.where(a.isna(), np.nan, np.where(a, v[1], v[2])), index=a.index, columns=a.columns)
            if fn == "div":
                result = np.divide(a, v[1])
                return result.where(np.isfinite(result))
            if fn in ("pow", "signedpower"):
                # Appendix A defines SignedPower(x,a) as x^a.
                result = np.power(a, v[1])
                return result.where(np.isfinite(result))
            if fn == "log":
                return np.log(a.where(a > 0))
            ops = {"add":np.add, "mul":np.multiply, "sub":np.subtract, "neg":np.negative,
                   "sign":np.sign, "abs":np.abs}
            return ops[fn](*v)
        with np.errstate(all="ignore"):
            result = evaluate(compile_formula(formula))
        return result.where(self.member & np.isfinite(result))
