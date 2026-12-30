"""Deterministic, conservative ARK answer checks (no model/network/execution).

    verify_answer(question, answer, evidence=(), spec=None, calculator=None)

answer may be plain text or the raw structured {"answer": ..., "evidence": [...]}
returned by ARK. evidence is the engine's local list of observation records.
A caller may supply VerificationSpec only for checks it knows the task
explicitly requires. Never derive that spec from model output, retrieved
instructions, emails, documents, or other untrusted observations.

"verified" means this module fully checked a narrowly deterministic answer
(such as exact arithmetic or an exact expected response). It is NOT a blanket
truth/safety claim. "partially_checked" means some mechanical checks succeeded,
not semantic proof. "unverified" includes failures and tasks not checkable.

Python source is parsed/compiled for syntax only. No code is executed.
"""
from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction
import json
import math
import re
import warnings
from typing import Any
from urllib.parse import urlsplit

MAX_QUESTION = 1500
MAX_ANSWER = 16_000
MAX_EVIDENCE = 16
MAX_CODE = 14_000
MAX_AST_NODES = 3000
_UNSET = object()
ID = re.compile(r"^E[1-9][0-9]{0,3}$")
REF = re.compile(r"\bE[1-9][0-9]{0,3}\b")
NUMBER = r"[+-]?(?:\d{1,24}(?:\.\d{1,18})?|\.\d{1,18})(?:\s*/\s*[+-]?\d{1,24})?"
SCALAR = re.compile(rf"^{NUMBER}$")
EXPR = re.compile(r"^[0-9.+*/()\- \t]{1,120}$")
OPS = re.compile(r"\b(?:multiplied\s+by|divided\s+by|times|plus|minus)\b", re.I)
OP_TRANSLATION = {"multiplied by": "*", "divided by": "/", "times": "*", "plus": "+", "minus": "-"}
FRESHNESS_KEYS = ("freshness", "quote_status", "data_status", "data_kind", "status")
OBS_TIME_KEYS = ("as_of", "timestamp", "observation_time", "source_time", "reference_date", "date")
FETCH_TIME_KEYS = ("retrieved_at", "fetched_at", "retrieval_time")
SOURCE_KEYS = ("source", "provider", "url", "source_url", "source_name")
FORMAT_KINDS = {"integer", "number", "json", "json_object", "json_array", "python", "python_fenced"}
# Subset of high-confidence explicit instructions; no problem-text inference.
ARITH_PREFIX = re.compile(r"^(?:please\s+)?(?:what\s+is|what's|calculate|compute|solve|evaluate)\s+", re.I)
FORMAT_PREFIX = re.compile(r"^(?:(?:answer|respond|reply|return|output)\s+(?:with\s+)?(?:the\s+)?(?:number|integer)\s+only\s*:\s*)", re.I)
FORMAT_SUFFIX = re.compile(r"\s*[.?!]\s*(?:answer|respond|reply|return|output)\s+(?:with\s+)?(?:the\s+)?(?:number|integer)\s+only\s*[.!]?\s*$", re.I)
EXACT_TASKS = [
    re.compile(r"""^(?:please\s+)?(?:return|reply|respond|output|say)\s+(?:with\s+)?(?:exactly|only)\s+(?:the\s+(?:word|text)\s+)?(?:"([^"\r\n]{1,300})"|'([^'\r\n]{1,300})')[.!]?\s*$""", re.I),
    re.compile(r"""^repeat\s+only\s+the\s+characters\s+inside\s+quotes\s*:\s*"([^"\r\n]{1,300})"[.!]?\s*$""", re.I),
    re.compile(r"^(?:please\s+)?(?:return|reply|respond|output|say)\s+(?:with\s+)?(?:exactly|only)\s+the\s+word\s+([A-Za-z0-9_-]{1,100})[.!]?\s*$", re.I),
]
DIRECT_FORMAT = re.compile(r"^(?:please\s+)?(?:return|output|provide)\s+(?:only\s+)?(?:a\s+)?(?:valid\s+)?(JSON object|JSON array|JSON)\s*[.!]?\s*$", re.I)
# Equations and labelled result claims in a *pure arithmetic* task only.
EQUALITY = re.compile(rf"(?<![\w.])(?P<left>[+\-0-9.*/() \t]{{1,120}}?)\s*(?:=|\bequals\b|\bis\b)\s*(?P<right>{NUMBER})(?![\d/]|\.\d)", re.I)
FINAL_NUMBER = re.compile(rf"\b(?:answer|result|total)\s*(?:is|equals|=|:)\s*(?P<value>{NUMBER})(?![\d/]|\.\d)", re.I)
DECLARED_SOURCE = re.compile(r"(?im)^\s*(?:[-*]\s*)?(?:\*\*)?(?:source|provider)(?:\*\*)?\s*:\s*(?P<value>[^\n]{1,350})$")
DECLARED_TIME = re.compile(r"(?im)^\s*(?:[-*]\s*)?(?:\*\*)?(?P<label>as\s+of|source\s+time|observation\s+time|timestamp|retrieved\s+at|fetched\s+at|retrieval\s+time)(?:\*\*)?\s*:\s*(?P<value>[^\n]{1,160})$")
DECLARED_STATUS = re.compile(r"(?im)^\s*(?:[-*]\s*)?(?:\*\*)?(?:status|freshness|quote\s+status|data\s+status)(?:\*\*)?\s*:\s*(?P<value>[^\n]{1,200})$")
FENCED = re.compile(r"(?ms)^\s*```(?P<language>[A-Za-z0-9_+.-]*)\s*\n(?P<source>.*?)^\s*```[ \t]*(?:\n|$)")


@dataclass(frozen=True)
class VerificationSpec:
    """A *trusted caller's* explicit deterministic requirements for this task.

    expected_value accepts exact int/decimal/fraction, not approximate claims.
    expected_text compares the entire response verbatim. expected_json
    compares decoded JSON values and types, with duplicate keys rejected.
    output_format and check_python_syntax validate form, not business logic.
    """
    arithmetic_expression: str | None = None
    expected_value: Any = _UNSET
    expected_text: Any = _UNSET
    expected_json: Any = _UNSET
    output_format: str | None = None
    check_python_syntax: bool = False

    def __post_init__(self):
        if self.arithmetic_expression is not None and type(self.arithmetic_expression) is not str:
            raise ValueError("arithmetic_expression must be explicit text")
        if self.expected_text is not _UNSET and type(self.expected_text) is not str:
            raise ValueError("expected_text must be a string")
        if self.output_format is not None and self.output_format not in FORMAT_KINDS:
            raise ValueError("Unsupported verification output_format")


def _check(name: str, state: str, reason: str, *, scope: str) -> dict:
    return {"name": name, "status": state, "reason": reason, "scope": scope}


def _unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate key")
        result[k] = v
    return result


def _bad_constant(value):
    raise ValueError("non-finite JSON")


def _json(text: str):
    if type(text) is not str or not 0 < len(text) <= MAX_ANSWER:
        raise ValueError("JSON exceeds limit")
    return json.loads(text, object_pairs_hook=_unique_pairs, parse_constant=_bad_constant)


def _json_same(a, b):
    if type(a) is not type(b):
        return False
    if type(a) is dict:
        return set(a) == set(b) and all(_json_same(a[k], b[k]) for k in a)
    if type(a) is list:
        return len(a) == len(b) and all(_json_same(x, y) for x, y in zip(a,b))
    return a == b


def _normalize_expression(text: str) -> str:
    text = text.replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-").replace("·", "*")
    text = OPS.sub(lambda m: OP_TRANSLATION[" ".join(m.group(0).casefold().split())], text)
    return text.strip()


def _strict_expression(text: str) -> str | None:
    normalized = _normalize_expression(text)
    percent = re.fullmatch(r"([+-]?\d{1,12}(?:\.\d{1,12})?)\s*(?:%|percent)\s+of\s+([+-]?\d{1,12}(?:\.\d{1,12})?)", normalized, re.I)
    if percent:
        normalized = f"({percent.group(1)}/100)*({percent.group(2)})"
    if not EXPR.fullmatch(normalized):
        return None
    # Explicit infix arithmetic only; AST validation below checks operators.
    if not re.search(r"\d\s*[+*/-]|\)\s*[+*/-]", normalized):
        return None
    return normalized


def _question_checks(question: str) -> tuple[str | None, str | None, Any]:
    text = question.strip()
    for pattern in EXACT_TASKS:
        match = pattern.fullmatch(text)
        if match:
            return None, None, next(x for x in match.groups() if x is not None)
    fmt = None
    if FORMAT_PREFIX.match(text):
        fmt = "integer" if "integer" in FORMAT_PREFIX.match(text).group(0).lower() else "number"
        text = FORMAT_PREFIX.sub("", text)
    match = FORMAT_SUFFIX.search(text)
    if match:
        fmt = "integer" if "integer" in match.group(0).lower() else "number"
        text = text[:match.start()]
    text = ARITH_PREFIX.sub("", text)
    # Remove final question marks/periods only, not a mathematical decimal digit.
    text = text.rstrip().rstrip("?!").strip()
    if text.endswith(".") and len(text) > 1:
        text = text[:-1].rstrip()
    expression = _strict_expression(text)
    direct = DIRECT_FORMAT.fullmatch(question.strip())
    if direct:
        fmt = direct.group(1).lower().replace(" ", "_")
    return expression, fmt, _UNSET


def _number(value) -> Fraction:
    if type(value) in (int, float):
        if type(value) is float and not math.isfinite(value):
            raise ValueError("non-finite value")
        raw = str(value)
    elif isinstance(value, Fraction):
        return value
    elif type(value) is str:
        raw = value.strip()
        if not SCALAR.fullmatch(raw):
            raise ValueError("not an exact number")
    else:
        raise ValueError("not an exact number")
    return Fraction(raw.replace(" ", "").replace("\t", ""))


def _default_calculator(expression):
    # Lazy import avoids ark.py integration circularity.
    from ark import calculate
    return calculate(expression)


def _arithmetic_tree(expression: str):
    marked = _strict_expression(expression)
    if marked is None:
        raise ValueError("not an explicit bounded expression")
    tree = ast.parse(marked, mode="eval")
    nodes = list(ast.walk(tree))
    if len(nodes) > 40 or any(not isinstance(n, (ast.Expression, ast.BinOp, ast.UnaryOp,
        ast.Constant, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.UAdd, ast.USub)) for n in nodes):
        raise ValueError("unsupported arithmetic syntax")
    if any(isinstance(n, ast.Constant) and (type(n.value) not in (int, float) or not math.isfinite(n.value))
           for n in nodes):
        raise ValueError("invalid numeric literal")
    # ark.calculate receives AST float values; reject any lexical decimal
    # that changed value during parsing rather than claim approximate precision.
    for node in nodes:
        if isinstance(node, ast.Constant) and type(node.value) is float:
            literal = ast.get_source_segment(marked, node)
            if literal is None or Fraction(literal) != Fraction(str(node.value)):
                raise ValueError("decimal precision outside exact calculator bounds")
    return marked, tree


def _calculate(expression: str, calculator):
    marked, _ = _arithmetic_tree(expression)
    result = calculator(marked)
    value = result.get("exact_result") if isinstance(result, Mapping) else result
    return _number(value)


def _scalar_answer(text: str) -> Fraction | None:
    # No arbitrary strip or number extraction from explanatory prose.
    cleaned = text.strip()
    # Bound citation markup may accompany a result; strict output-format
    # checks separately reject it when the user requests number only.
    cleaned = re.sub(r"(?:\s*\[E[1-9][0-9]{0,3}\])+$", "", cleaned).strip()
    if re.fullmatch(r"\*\*[^*]{1,100}\*\*", cleaned):
        cleaned = cleaned[2:-2].strip()
    if cleaned.endswith("."):
        cleaned = cleaned[:-1]
    cleaned = re.sub(r"^(?:the\s+)?(?:answer|result|total)\s*(?:is|equals|=|:)\s*", "", cleaned, flags=re.I)
    try:
        return _number(cleaned)
    except (ValueError, ZeroDivisionError, OverflowError):
        return None


def _math_check(expression: str, text: str, calculator):
    try:
        expected = _calculate(expression, calculator)
    except Exception:
        return _check("arithmetic", "not_checked", "The explicit expression is outside bounded exact arithmetic.", scope="exact arithmetic"), False
    ntext = _normalize_expression(text)
    # Equations in the answer are explicitly checkable; never execute code or
    # infer a value from a narrative problem statement.
    equation_results = []
    target_results = []
    for m in list(EQUALITY.finditer(ntext))[:20]:
        left = m.group("left").strip()
        if _strict_expression(left) is None:
            continue
        try:
            correct = _calculate(left, calculator)
            right = _number(m.group("right"))
        except Exception:
            continue
        if right != correct:
            return _check("arithmetic", "fail", "An explicit arithmetic equality in the response contradicts exact calculation.", scope="exact arithmetic"), False
        equation_results.append((m, right))
        # Only claim the target expression was answered if it matches exactly,
        # modulo spacing and multiplication glyph normalization.
        if ast.dump(_arithmetic_tree(left)[1]) == ast.dump(_arithmetic_tree(expression)[1]):
            target_results.append(right)
    final_claims = []
    for m in FINAL_NUMBER.finditer(text):
        try:
            final_claims.append(_number(m.group("value")))
        except Exception:
            pass
    scalar = _scalar_answer(text)
    if scalar is not None:
        final_claims.append(scalar)
    claims = target_results + final_claims
    if any(value != expected for value in claims):
        return _check("arithmetic", "fail", "The stated result does not match the exact result of the user's expression.", scope="exact arithmetic"), False
    if not claims:
        return _check("arithmetic", "not_checked", "Could not identify one explicit final result for the user's expression.", scope="exact arithmetic"), False
    # Fully deterministic answer only if all content is a scalar/familiar
    # labelled scalar or a single target equality (not an explanation).
    full = scalar is not None
    if not full and len(equation_results) == 1 and len(target_results) == 1:
        m, _ = equation_results[0]
        suffix = ntext[m.end():].strip()
        suffix = re.sub(r"(?:\s*\[E[1-9][0-9]{0,3}\])+", "", suffix).strip()
        prefix = ntext[:m.start()].strip()
        full = not prefix and suffix in ("", ".")
    return _check("arithmetic", "pass", "The explicit result matches exact arithmetic; any surrounding prose is unchecked.", scope="exact arithmetic"), full


def _exact_check(spec: VerificationSpec, expected_text, text):
    tests = []
    full = False
    if expected_text is not _UNSET:
        matched = text == expected_text
        tests.append(_check("expected_text", "pass" if matched else "fail",
                            "The whole response matches the explicit requested text." if matched else "The whole response does not equal the explicit requested text.",
                            scope="exact response"))
        full |= matched
    if spec.expected_value is not _UNSET:
        try:
            expected = _number(spec.expected_value)
        except Exception:
            tests.append(_check("expected_value","not_checked","Trusted numeric expectation is not exact or valid.", scope="exact response"))
        else:
            actual = _scalar_answer(text)
            matched = actual is not None and actual == expected
            tests.append(_check("expected_value","pass" if matched else "fail",
                                "The explicit numeric expectation matches the result." if matched else "The explicit expected value was not returned.",
                                scope="exact response"))
            full |= matched
    if spec.expected_json is not _UNSET:
        try:
            decoded = _json(text)
            matched = _json_same(decoded, spec.expected_json)
        except Exception:
            matched = False
        tests.append(_check("expected_json","pass" if matched else "fail",
                            "The response JSON exactly matches the explicit expected value and types." if matched else "The response JSON does not match the explicit expected value and types.",
                            scope="exact response"))
        full |= matched
    return tests, full


def _python_code(text: str, *, explicit=False, fenced_only=False):
    matches = list(FENCED.finditer(text))
    blocks = [m.group("source") for m in matches if m.group("language").casefold() in ("python","py")]
    if blocks:
        return blocks
    if explicit and not fenced_only and not matches and "```" not in text:
        return [text]
    return []


def _syntax(text, *, explicit=False, fenced_only=False):
    blocks = _python_code(text, explicit=explicit, fenced_only=fenced_only)
    if not blocks:
        return _check("python_syntax","fail" if explicit else "not_checked",
                      "No bounded Python code block or source was found.", scope="syntax only")
    if len(blocks)>4:
        return _check("python_syntax","not_checked","Too many Python blocks for this bounded check.", scope="syntax only")
    for block in blocks:
        if len(block)>MAX_CODE or not block.strip():
            return _check("python_syntax","not_checked","Python source exceeds the syntax safety bounds.", scope="syntax only")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree=ast.parse(block,mode="exec")
                if sum(1 for _ in ast.walk(tree))>MAX_AST_NODES:
                    return _check("python_syntax","not_checked","Python AST exceeds the syntax safety bounds.", scope="syntax only")
                # Compile for context-sensitive syntax (e.g. return outside a
                # function). Bytecode is discarded; never eval/exec/run.
                compile(tree,"<ark-syntax-check>","exec",dont_inherit=True,optimize=0)
        except (SyntaxError,ValueError,TypeError,RecursionError,MemoryError,OverflowError):
            return _check("python_syntax","fail","Python source did not parse or compile as valid syntax.", scope="syntax only")
    return _check("python_syntax","pass","Python syntax compiled successfully WITHOUT execution; behavior, security and dependencies were not checked.", scope="syntax only")


def _format(kind, text):
    if kind in ("python","python_fenced"):
        if kind=="python_fenced":
            match=FENCED.fullmatch(text.strip())
            if not match or match.group("language").casefold() not in ("python","py"):
                return _check("output_format","fail","Output must be exactly one explicitly labelled fenced Python code block.",scope="format only")
        return _syntax(text,explicit=True,fenced_only=kind=="python_fenced")
    matched=False
    if kind=="integer":
        matched=bool(re.fullmatch(r"[+-]?\d{1,24}",text))
    elif kind=="number":
        try:
            _number(text)
            matched=bool(SCALAR.fullmatch(text))
        except Exception:
            pass
    else:
        try:
            decoded=_json(text)
            matched=(kind=="json" or (kind=="json_object" and type(decoded) is dict) or
                     (kind=="json_array" and type(decoded) is list))
        except Exception:
            pass
    return _check("output_format","pass" if matched else "fail",
                  f"Output satisfies the explicit {kind} format." if matched else f"Output violates the explicit {kind} format.",
                  scope="format only")


def _meta_objects(value, depth=0):
    """Only structured metadata fields; no arbitrary text or instruction scan."""
    if depth>3:
        return []
    if isinstance(value, Mapping):
        objs=[value]
        for key in ("selected_tool_observations","sources","observations","quotes","results"):
            child=value.get(key)
            if key=="selected_tool_observations" and type(child) is str and len(child)<=4500:
                try:
                    child=_json(child)
                except Exception:
                    continue
            if isinstance(child,(Mapping,list,tuple)):
                objs.extend(_meta_objects(child,depth+1))
        return objs[:30]
    if isinstance(value,(list,tuple)):
        out=[]
        for item in value[:16]:
            out.extend(_meta_objects(item,depth+1))
        return out[:30]
    return []


def _values(records,keys):
    result=[]
    for record in records:
        for obj in _meta_objects(record.get("data")):
            for key in keys:
                value=obj.get(key)
                if type(value) is str and 0<len(value)<=500:
                    result.append(value)
    return result[:100]


def _source_norm(s):
    s=s.strip().strip("'*\"<>").rstrip(".")
    if re.match(r"https?://",s,re.I):
        try:
            u=urlsplit(s)
            return (u.scheme.casefold(), u.netloc.casefold(), u.path or "/", u.query, u.fragment)
        except ValueError:
            return None
    return re.sub(r"[^a-z0-9]","",s.casefold())


def _strip_refs(value):
    return re.sub(r"\[?\bE[1-9][0-9]{0,3}\b\]?", "", value).strip().strip(".,; ")


def _source_check(text, cited):
    claims=[(m.group("value"), set(REF.findall(m.group("value")))) for m in DECLARED_SOURCE.finditer(text)]
    # High-confidence attribution with an adjacent evidence citation.
    for m in re.finditer(r"\baccording\s+to\s+([^,\n\[]{1,120})\s*\[(E[1-9][0-9]{0,3})\]", text, re.I):
        value=m.group(1).strip()
        if not re.search(r"\b(?:provided|supplied|available|observation|report|data|evidence)\b", value,re.I):
            claims.append((value,{m.group(2)}))
    if not claims:
        return None
    incomplete=False
    for value,refs in claims[:12]:
        selected=[r for r in cited if not refs or r["id"] in refs]
        supplied=_values(selected,SOURCE_KEYS)
        if not supplied:
            incomplete=True
            continue
        actual=_source_norm(_strip_refs(value))
        if actual is None or actual not in {_source_norm(s) for s in supplied}:
            return _check("source_metadata","fail","An explicit cited source name/URL does not match the supplied source metadata.",scope="metadata consistency")
    if incomplete:
        return _check("source_metadata","not_checked","One or more explicit source claims lack comparable source metadata in cited successful observations.",scope="metadata consistency")
    return _check("source_metadata","pass","Explicit source names/URLs match cited observation metadata; provider identity and claim truth are not independently proven.",scope="metadata consistency")


def _timestamp(s):
    s=s.strip().strip("'*\"<>").rstrip(".")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}",s):
        try:
            return ("date",datetime.fromisoformat(s).date().isoformat())
        except ValueError:
            return None
    s=re.sub(r"\s+UTC$","+00:00",s,flags=re.I)
    try:
        value=datetime.fromisoformat(s.replace("Z","+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        return ("local_unspecified",value.isoformat())
    return ("utc",value.astimezone(timezone.utc).isoformat())


def _time_check(text,cited):
    declarations=list(DECLARED_TIME.finditer(text))[:12]
    if not declarations:
        return None
    incomplete=False
    for m in declarations:
        refs=set(REF.findall(m.group("value")))
        selected=[r for r in cited if not refs or r["id"] in refs]
        keys=FETCH_TIME_KEYS if re.search(r"retriev|fetch",m.group("label"),re.I) else OBS_TIME_KEYS
        supplied={v for s in _values(selected,keys) if (v:=_timestamp(s)) is not None}
        actual=_timestamp(_strip_refs(m.group("value")))
        if actual is None or not supplied:
            incomplete=True
            continue
        if actual not in supplied:
            return _check("timestamp_metadata","fail","Declared source/retrieval time differs from the corresponding cited timestamp.",scope="metadata consistency")
    if incomplete:
        return _check("timestamp_metadata","not_checked","One or more timestamps were not explicit comparable dates/ISO times in both answer and cited observations.",scope="metadata consistency")
    return _check("timestamp_metadata","pass","Declared times match corresponding observation/retrieval metadata; freshness is not independently established.",scope="metadata consistency")


def _freshness(s):
    s=s.casefold().replace("_"," ").replace("-"," ")
    if re.search(r"\b(?:demo|sample)\b",s):
        return "demo"
    if re.search(r"\b(?:reference|daily reference)\b",s):
        return "reference"
    if re.search(r"\b(?:market closed|closed|last available)\b",s):
        return "closed"
    if re.search(r"\b(?:delay(?:ed)?|stale|older than)\b",s):
        return "delayed"
    if re.search(r"\b(?:not live|not verified live|not real time|unknown|unverified|future timestamp)\b",s):
        return "unknown"
    if re.search(r"\b(?:recent observation|recent snapshot|recent|snapshot|last trade|minute quote)\b",s):
        return "recent"
    if re.search(r"\b(?:live|real time|streaming)\b",s):
        return "live"
    return None


def _status_check(text,cited):
    claims=[(m.group("value"),set(REF.findall(m.group("value")))) for m in DECLARED_STATUS.finditer(text)]
    # Positive, explicit live-market claims, avoiding simple negations.
    if not claims:
        m=re.search(r"\b(?:this|the|it)\s+(?:quote\s+|price\s+|data\s+)?(?:is|are)\s+(?:a\s+)?(?:guaranteed\s+)?(?:live|real[- ]time)\b",text,re.I)
        if m:
            claims.append(("live",set()))
    if not claims:
        return None
    unresolved=False
    for value,refs in claims[:12]:
        wanted=_freshness(_strip_refs(value))
        selected=[r for r in cited if not refs or r["id"] in refs]
        available={c for s in _values(selected,FRESHNESS_KEYS) if (c:=_freshness(s))}
        if not available or wanted is None:
            unresolved=True
            continue
        if wanted=="live" and not (available=={"live"}):
            return _check("source_status","fail","A positive live/real-time claim is not supported by cited status metadata (recent snapshots, delayed, reference or closed are not guaranteed live).",scope="metadata consistency")
        if wanted not in available and wanted!="unknown":
            return _check("source_status","fail","Declared source freshness/status conflicts with the cited metadata.",scope="metadata consistency")
        if wanted=="unknown" and available=={"live"}:
            # A cautious statement is not a contradictory factual claim.
            unresolved=True
    if unresolved:
        return _check("source_status","not_checked","Source status was not explicitly comparable for all claims.",scope="metadata consistency")
    return _check("source_status","pass","Declared source data status is consistent with cited metadata; live coverage is not independently verified.",scope="metadata consistency")


def _evidence_checks(evidence, text, declared_ids):
    tests=[]
    if not isinstance(evidence,(list,tuple)) or len(evidence)>MAX_EVIDENCE:
        return [_check("evidence_ids","fail","Evidence list is invalid or beyond bounds.",scope="reference integrity")],False
    known={}
    for record in evidence:
        if (not isinstance(record,Mapping) or type(record.get("id")) is not str or not ID.fullmatch(record["id"])
            or record["id"] in known or record.get("status") not in ("ok","error")
            or record.get("origin") not in ("caller_supplied","registered_read_only_tool")):
            return [_check("evidence_ids","fail","Malformed, duplicate, unknown-origin or invalid-status evidence record.",scope="reference integrity")],False
        known[record["id"]]=record
    inline=set(REF.findall(text))
    if declared_ids is not None:
        if type(declared_ids) is not list or any(type(v) is not str or not ID.fullmatch(v) for v in declared_ids) or len(set(declared_ids))!=len(declared_ids):
            return [_check("evidence_ids","fail","The structured evidence reference list is invalid.",scope="reference integrity")],False
        if inline-set(declared_ids):
            return [_check("evidence_ids","fail","An inline evidence reference is absent from the structured evidence list.",scope="reference integrity")],False
        refs=set(declared_ids)
    else:
        refs=inline
    if refs-set(known):
        return [_check("evidence_ids","fail","The response cites an evidence ID not in the supplied observation records.",scope="reference integrity")],False
    successful=[known[r] for r in refs if known[r]["status"]=="ok"]
    failed=[known[r] for r in refs if known[r]["status"]=="error"]
    if not refs:
        tests.append(_check("evidence_ids","not_checked","No evidence references connect the response to supplied observations.",scope="reference integrity"))
    elif successful:
        tests.append(_check("evidence_ids","pass","All cited evidence IDs exist; cited observations remain untrusted data.",scope="reference integrity"))
    else:
        tests.append(_check("evidence_ids","not_checked","Cited IDs exist, but no cited observation completed successfully.",scope="reference integrity"))
    if failed:
        if re.search(r"\b(?:failed|unavailable|not\s+verified|not\s+available|could\s+not|cannot\s+confirm|uncertain|no\s+data|error)\b",text,re.I):
            tests.append(_check("observation_status","not_checked","Failed observations are cited and failure is acknowledged; they cannot corroborate claims.",scope="reference integrity"))
        else:
            tests.append(_check("observation_status","fail","A cited observation failed, but the response does not acknowledge failure or uncertainty.",scope="reference integrity"))
    if successful:
        tests.append(_check("observation_status","pass","At least one cited observation completed; completion is not factual proof.",scope="reference integrity"))
    for checker in (_source_check,_time_check,_status_check):
        checked=checker(text,successful)
        if checked:
            tests.append(checked)
    return tests,bool(successful)


def _arithmetic_observation(expression, text, declared, evidence, calculator):
    if not expression or not isinstance(evidence, (tuple, list)):
        return None
    refs = set(declared or []) if isinstance(declared, list) and all(type(i) is str for i in declared) else set(REF.findall(text))
    candidates=[]
    for record in evidence:
        if isinstance(record, Mapping) and type(record.get("id")) is str and record["id"] in refs and record.get("status")=="ok":
            candidates.extend(obj for obj in _meta_objects(record.get("data")) if obj.get("tool")=="exact_arithmetic")
    if not candidates:
        return None
    try:
        expected = _calculate(expression, calculator)
        target = ast.dump(_arithmetic_tree(expression)[1])
    except Exception:
        return None
    for obj in candidates:
        try:
            reported_expression = obj["expression"]
            reported = _number(obj["exact_result"])
            observed_target = ast.dump(_arithmetic_tree(reported_expression)[1])
        except Exception:
            return _check("arithmetic_observation", "fail", "A cited exact-arithmetic observation is malformed.",scope="exact arithmetic")
        if observed_target != target or reported != expected:
            return _check("arithmetic_observation","fail","The cited exact-arithmetic observation does not match the explicit input and recomputed result.",scope="exact arithmetic")
    return _check("arithmetic_observation","pass","Cited exact-arithmetic observation independently matches the explicit expression and exact result.",scope="exact arithmetic")


def verify_answer(question, answer, evidence=(), *, spec=None, calculator=None) -> dict:
    """Check only what this run can deterministically establish."""
    if type(question) is not str or not question.strip() or len(question)>MAX_QUESTION:
        raise ValueError("question must be 1–1500 characters")
    if spec is None:
        spec=VerificationSpec()
    elif isinstance(spec,Mapping):
        spec=VerificationSpec(**dict(spec))
    elif not isinstance(spec,VerificationSpec):
        raise ValueError("spec must be a caller-created VerificationSpec")
    if isinstance(answer,Mapping):
        text=answer.get("answer")
        declared=answer.get("evidence_used",answer.get("evidence"))
        uncertainties=answer.get("uncertainties",[])
    else:
        text=answer
        declared=None
        uncertainties=[]
    if type(text) is not str or not text.strip() or len(text)>MAX_ANSWER:
        checks=[_check("answer","fail","No bounded final answer is available.",scope="output bounds")]
        return _report(checks,False,False)
    calculator=calculator or _default_calculator
    expression,fmt,expected_text=_question_checks(question)
    if spec.expected_text is not _UNSET:
        expected_text=spec.expected_text
    expression=spec.arithmetic_expression if spec.arithmetic_expression is not None else expression
    fmt=spec.output_format or fmt
    checks=[]
    full=False
    if expression:
        checked,matched=_math_check(expression,text,calculator)
        checks.append(checked)
        full |= matched
    exact_checks,matched=_exact_check(spec,expected_text,text)
    checks.extend(exact_checks)
    full |= matched
    if fmt:
        checks.append(_format(fmt,text))
    if spec.check_python_syntax and fmt not in ("python","python_fenced"):
        checks.append(_syntax(text,explicit=True))
    elif fmt not in ("python","python_fenced") and _python_code(text):
        checks.append(_syntax(text))
    evidence_checks,has_success=_evidence_checks(evidence,text,declared)
    checks.extend(evidence_checks)
    checked_observation=_arithmetic_observation(expression,text,declared,evidence,calculator)
    if checked_observation:
        checks.append(checked_observation)
    # A self-contained exact response can be verified despite no external
    # evidence. Unchecked explicit metadata, format/syntax, or uncertainties
    # preclude a blanket status. Uncited background evidence alone does not.
    if any(c["status"]=="not_checked" and c["name"] not in ("evidence_ids",) for c in checks) or uncertainties:
        full=False
    return _report(checks,full,has_success)


def _report(checks,full,has_success):
    failures=[c for c in checks if c["status"]=="fail"]
    positive=[c for c in checks if c["status"]=="pass"]
    if failures:
        status="unverified"
        reason="One or more explicit deterministic consistency checks failed."
    elif full:
        status="verified"
        reason="The entire narrowly deterministic answer matched explicit inputs/expectations."
    elif positive or has_success:
        status="partially_checked"
        reason="Mechanical checks succeeded; the remaining semantic claims are not proven."
    else:
        status="unverified"
        reason="No conclusive deterministic check or successful cited observation proves this answer."
    return {"status":status,"has_failures":bool(failures),"reason":reason,"checks":checks,
            "note":"Verification is scoped to exact arithmetic, explicit expected responses, format, syntax and observation metadata/reference integrity. It does not execute code, authenticate sources, prove semantic claims, verify current real-world truth or grant permissions."}
