from __future__ import annotations

from dataclasses import dataclass
from typing import List


JAVA_KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
    "class", "const", "continue", "default", "do", "double", "else", "enum",
    "extends", "final", "finally", "float", "for", "goto", "if", "implements",
    "import", "instanceof", "int", "interface", "long", "native", "new",
    "package", "private", "protected", "public", "return", "short", "static",
    "strictfp", "super", "switch", "synchronized", "this", "throw", "throws",
    "transient", "try", "void", "volatile", "while", "true", "false", "null",
    "record", "sealed", "permits", "non-sealed", "yield", "var",
}

MULTI_CHAR_OPS = (
    ">>>=", ">>>", "<<=", ">>=", "::", "->", "&&", "||", "==", "!=",
    "<=", ">=", "++", "--", "+=", "-=", "*=", "/=", "&=", "|=", "^=",
    "%=", "<<", ">>", "...",
)


@dataclass(frozen=True)
class Token:
    kind: str   # IDENT, KEYWORD, NUMBER, STRING, CHAR, COMMENT, WS, OP, PUNCT
    value: str
    start: int
    end: int
    line: int
    col: int


def tokenize_java(source: str) -> List[Token]:
    """Lexer exacto de Java que preserva offsets de caracteres y nunca confunde strings ni comentarios."""
    tokens: List[Token] = []
    n = len(source)
    i = 0
    line = 1
    col = 1

    def _advance(count: int) -> None:
        nonlocal i, line, col
        for _ in range(count):
            if source[i] == "\n":
                line += 1
                col = 1
            else:
                col += 1
            i += 1

    while i < n:
        ch = source[i]
        start = i
        start_line = line
        start_col = col

        # Espacios en blanco
        if ch in " \t\r\n\f":
            while i < n and source[i] in " \t\r\n\f":
                _advance(1)
            tokens.append(Token("WS", source[start:i], start, i, start_line, start_col))
            continue

        # Comentario de línea //
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            _advance(2)
            while i < n and source[i] != "\n":
                _advance(1)
            tokens.append(Token("COMMENT", source[start:i], start, i, start_line, start_col))
            continue

        # Comentario de bloque /* ... */
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            _advance(2)
            while i < n:
                if source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                    _advance(2)
                    break
                _advance(1)
            tokens.append(Token("COMMENT", source[start:i], start, i, start_line, start_col))
            continue

        # Text block """..."""
        if source.startswith('"""', i):
            _advance(3)
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    _advance(2)
                    continue
                if source.startswith('"""', i):
                    _advance(3)
                    break
                _advance(1)
            tokens.append(Token("STRING", source[start:i], start, i, start_line, start_col))
            continue

        # String literal "..."
        if ch == '"':
            _advance(1)
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    _advance(2)
                    continue
                if source[i] == '"':
                    _advance(1)
                    break
                if source[i] == "\n":
                    break
                _advance(1)
            tokens.append(Token("STRING", source[start:i], start, i, start_line, start_col))
            continue

        # Char literal '...'
        if ch == "'":
            _advance(1)
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    _advance(2)
                    continue
                if source[i] == "'":
                    _advance(1)
                    break
                if source[i] == "\n":
                    break
                _advance(1)
            tokens.append(Token("CHAR", source[start:i], start, i, start_line, start_col))
            continue

        # Identificadores y keywords
        if ch.isalpha() or ch in ("_", "$"):
            _advance(1)
            while i < n and (source[i].isalnum() or source[i] in ("_", "$")):
                _advance(1)
            val = source[start:i]
            kind = "KEYWORD" if val in JAVA_KEYWORDS else "IDENT"
            tokens.append(Token(kind, val, start, i, start_line, start_col))
            continue

        # Números (decimales, hex, binarios, floats con _)
        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            _advance(1)
            while i < n and (source[i].isalnum() or source[i] in ("_", ".")):
                if source[i] in ("e", "E", "p", "P") and i + 1 < n and source[i + 1] in ("+", "-"):
                    _advance(2)
                    continue
                _advance(1)
            tokens.append(Token("NUMBER", source[start:i], start, i, start_line, start_col))
            continue

        # Operadores multi-carácter
        matched_op = None
        for op in MULTI_CHAR_OPS:
            if source.startswith(op, i):
                matched_op = op
                break
        if matched_op:
            _advance(len(matched_op))
            tokens.append(Token("OP", matched_op, start, i, start_line, start_col))
            continue

        # Puntuación / operadores simples
        _advance(1)
        kind = "PUNCT" if ch in "(){}[];,.@" else "OP"
        tokens.append(Token(kind, ch, start, i, start_line, start_col))

    return tokens


def code_tokens(tokens: List[Token]) -> List[Token]:
    """Filtra espacios y comentarios dejando solo tokens significativos de código Java."""
    return [t for t in tokens if t.kind not in ("WS", "COMMENT")]
