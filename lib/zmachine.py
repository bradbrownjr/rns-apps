"""Run version 3 Z-machine stories (Zork I-III) one command at a time.

NomadNet pages have no live session, so the game stops whenever it asks for a
command. state() is then saved and the next request carries on from it.

Written from the Z-Machine Standards Document 1.1:
https://inform-fiction.org/zmachine/standards/z1point1/
Section numbers below refer to it.
"""
import base64
import random
import zlib

ALPHABETS = ("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
             " \n0123456789.,!?_#'\"/\\-:()")  # 3.5.3; entry 0 of A2 is the ZSCII escape
MAX_STEPS = 3000000  # a normal turn takes a few thousand
MAX_OUTPUT = 60000


class ZError(Exception):
    """The story did something the standard doesn't allow."""


def signed(value):
    return value - 65536 if value & 0x8000 else value


class Machine:
    def __init__(self, story, state=None):
        if len(story) < 64 or story[0] != 3:
            raise ZError("not a version 3 story")
        self.story = bytes(story)
        self.saved = None  # what the player's SAVE command stored
        self.dice = random.SystemRandom()
        self._reset()
        if state:
            self.saved = state.get("saved")
            self._load(state["now"])

    # --- setup and saved state

    def _reset(self):
        self.mem = bytearray(self.story)
        self.static = self._word(0x0e)
        self.objects = self._word(0x0a)
        self.globals = self._word(0x0c)
        self.abbrevs = self._word(0x18)
        self._header()
        self.pc = self._word(0x06)
        self.stack = []
        # A frame is [return pc, store variable, locals, caller's stack].
        self.frames = []
        self.locals = []
        self.pending = None  # (text buffer, parse buffer) while waiting for a command
        self.finished = False
        self.out = []
        self.out_size = 0
        self.window = 0
        self.tables = []  # output stream 3 (7.1.2.1)
        self.screen_on = True
        self._read_dictionary()

    def _header(self):
        # Flags 1 (11.1): a status line is available, no split screen, fixed pitch by default.
        self.mem[1] = self.mem[1] & 0b10001111

    def _snapshot(self):
        size = self.static
        delta = bytes(a ^ b for a, b in zip(self.mem[:size], self.story[:size]))
        return {"mem": base64.b64encode(zlib.compress(delta, 9)).decode("ascii"),
                "pc": self.pc, "stack": list(self.stack), "locals": list(self.locals),
                "frames": [[pc, var, list(loc), list(st)] for pc, var, loc, st in self.frames],
                "pending": list(self.pending) if self.pending else None,
                "finished": self.finished}

    def _load(self, snap):
        size = self.static
        delta = zlib.decompress(base64.b64decode(snap["mem"]))
        if len(delta) != size:
            raise ZError("saved game is for another story")
        self.mem[:size] = bytes(a ^ b for a, b in zip(delta, self.story[:size]))
        self._header()
        self.pc = snap["pc"]
        self.stack = list(snap["stack"])
        self.locals = list(snap["locals"])
        self.frames = [[pc, var, list(loc), list(st)] for pc, var, loc, st in snap["frames"]]
        self.pending = tuple(snap["pending"]) if snap["pending"] else None
        self.finished = snap["finished"]
        self.tables = []
        self.window = 0

    def state(self):
        """Everything needed to carry on later, ready for JSON."""
        return {"now": self._snapshot(), "saved": self.saved}

    # --- memory

    def _word(self, addr):
        return self.mem[addr] << 8 | self.mem[addr + 1]

    def _set_byte(self, addr, value):
        if not 0 <= addr < self.static:
            raise ZError("write outside dynamic memory")
        self.mem[addr] = value & 255

    def _set_word(self, addr, value):
        self._set_byte(addr, value >> 8)
        self._set_byte(addr + 1, value)

    def _get(self, var):
        if var == 0:
            return self.stack.pop()
        if var < 16:
            return self.locals[var - 1]
        return self._word(self.globals + 2 * (var - 16))

    def _set(self, var, value):
        value &= 65535
        if var == 0:
            self.stack.append(value)
        elif var < 16:
            self.locals[var - 1] = value
        else:
            self._set_word(self.globals + 2 * (var - 16), value)

    # Opcodes that name a variable change the top of the stack in place (6.3.4).
    def _peek(self, var):
        return self.stack[-1] if var == 0 else self._get(var)

    def _poke(self, var, value):
        if var == 0:
            self.stack[-1] = value & 65535
        else:
            self._set(var, value)

    # --- text (section 3)

    def _text(self, addr, depth=0):
        chars = []
        while True:
            word = self._word(addr)
            addr += 2
            chars += (word >> 10 & 31, word >> 5 & 31, word & 31)
            if word & 0x8000:
                break
        out, shift, n = [], 0, 0
        while n < len(chars):
            c = chars[n]
            n += 1
            if c in (4, 5):
                shift = c - 3
                continue
            if c == 0:
                out.append(" ")
            elif c < 4:
                if n < len(chars) and depth == 0:
                    entry = self._word(self.abbrevs + 2 * (32 * (c - 1) + chars[n]))
                    out.append(self._text(entry * 2, 1)[0])
                n += 1
            elif shift == 2 and c == 6:
                if n + 1 < len(chars):
                    out.append(self._zscii(chars[n] << 5 | chars[n + 1]))
                n += 2
            else:
                out.append(ALPHABETS[shift][c - 6])
            shift = 0
        return "".join(out), addr

    @staticmethod
    def _zscii(code):
        if code == 13:
            return "\n"
        return chr(code) if 32 <= code < 127 else ("" if code == 0 else "?")

    def _print(self, text):
        if self.tables:
            self.tables[-1][1].append(text)
        elif self.screen_on and self.window == 0:
            self.out_size += len(text)
            if self.out_size > MAX_OUTPUT:
                raise ZError("too much text")
            self.out.append(text)

    def _encode(self, word):
        """Dictionary form: six Z-characters in two words (3.7)."""
        chars = []
        for ch in word:
            if ch in ALPHABETS[0]:
                chars.append(ALPHABETS[0].index(ch) + 6)
            elif ch in ALPHABETS[2][1:]:
                chars += (5, ALPHABETS[2].index(ch, 1) + 6)
            else:
                chars += (5, 6, ord(ch) >> 5 & 31, ord(ch) & 31)
        chars = (chars + [5] * 6)[:6]
        return (chars[0] << 10 | chars[1] << 5 | chars[2],
                chars[3] << 10 | chars[4] << 5 | chars[5] | 0x8000)

    def _read_dictionary(self):
        addr = self._word(0x08)
        count = self.mem[addr]
        self.separators = {chr(c) for c in self.mem[addr + 1:addr + 1 + count]}
        addr += 1 + count
        size, entries = self.mem[addr], self._word(addr + 1)
        self.words = {}
        for n in range(entries):
            entry = addr + 3 + n * size
            self.words.setdefault((self._word(entry), self._word(entry + 2)), entry)

    def _tokenise(self, text, parse):
        tokens, start = [], None
        for n, ch in enumerate(text + " "):
            if ch == " " or ch in self.separators:
                if start is not None:
                    tokens.append((start, text[start:n]))
                    start = None
                if ch != " ":
                    tokens.append((n, ch))
            elif start is None:
                start = n
        tokens = tokens[:self.mem[parse]]
        self._set_byte(parse + 1, len(tokens))
        for n, (at, word) in enumerate(tokens):
            entry = parse + 2 + 4 * n
            self._set_word(entry, self.words.get(self._encode(word), 0))
            self._set_byte(entry + 2, len(word))
            self._set_byte(entry + 3, at + 1)

    # --- objects (section 12)

    def _obj(self, number):
        if not 1 <= number <= 255:
            raise ZError("no such object")
        return self.objects + 62 + 9 * (number - 1)

    def _remove(self, number):
        obj = self._obj(number)
        parent = self.mem[obj + 4]
        if parent:
            sibling = self.mem[obj + 5]
            at = self._obj(parent) + 6
            for _ in range(256):
                if self.mem[at] in (0, number):
                    break
                at = self._obj(self.mem[at]) + 5
            if self.mem[at] == number:
                self._set_byte(at, sibling)
        self._set_byte(obj + 4, 0)
        self._set_byte(obj + 5, 0)

    def _props(self, number):
        """(property number, size, data address) in the order stored."""
        addr = self._word(self._obj(number) + 7)
        addr += 1 + 2 * self.mem[addr]
        while self.mem[addr]:
            size = (self.mem[addr] >> 5) + 1
            yield self.mem[addr] & 31, size, addr + 1
            addr += 1 + size

    def _prop(self, number, prop):
        return next((p for p in self._props(number) if p[0] == prop), None) if number else None

    def _name(self, number):
        addr = self._word(self._obj(number) + 7)
        return self._text(addr + 1)[0] if self.mem[addr] else ""

    # --- calls and branches

    def _call(self, args, store):
        if not args or not args[0]:
            self._set(store, 0)
            return
        addr = args[0] * 2
        count = self.mem[addr]
        if count > 15 or len(self.frames) > 1000:
            raise ZError("bad call")
        new = [self._word(addr + 1 + 2 * n) for n in range(count)]
        for n, value in enumerate(args[1:count + 1]):
            new[n] = value
        self.frames.append([self.pc, store, self.locals, self.stack])
        self.locals, self.stack = new, []
        self.pc = addr + 1 + 2 * count

    def _return(self, value):
        if not self.frames:
            raise ZError("return from the main routine")
        self.pc, store, self.locals, self.stack = self.frames.pop()
        self._set(store, value)

    def _branch(self, test):
        first = self.mem[self.pc]
        self.pc += 1
        offset = first & 63
        if not first & 64:
            offset = offset << 8 | self.mem[self.pc]
            self.pc += 1
            if offset & 0x2000:
                offset -= 0x4000
        if bool(test) == bool(first & 128):
            if offset in (0, 1):
                self._return(offset)
            else:
                self.pc += offset - 2

    def _store(self, value):
        var = self.mem[self.pc]
        self.pc += 1
        self._set(var, value)

    # --- running

    def _operand(self, kind):
        if kind == 0:
            value = self._word(self.pc)
            self.pc += 2
            return value
        value = self.mem[self.pc]
        self.pc += 1
        return value if kind == 1 else self._get(value)

    def run(self, command=None):
        """Play until the story wants a command or ends. Returns what it printed."""
        self.out, self.out_size = [], 0
        if self.finished:
            return ""
        if self.pending:
            if command is None:
                return ""
            self._accept(command)
        try:
            for _ in range(MAX_STEPS):
                self._step()
                if self.pending or self.finished:
                    return "".join(self.out)
        except (IndexError, RecursionError) as err:
            raise ZError("story ran off the end of memory") from err
        raise ZError("story didn't stop")

    def _accept(self, command):
        text, parse = self.pending
        self.pending = None
        limit = max(0, self.mem[text] - 1)
        line = "".join(c for c in command.lower() if 32 <= ord(c) < 127)[:limit]
        for n, ch in enumerate(line):
            self._set_byte(text + 1 + n, ord(ch))
        self._set_byte(text + 1 + len(line), 0)
        self._tokenise(line, parse)

    def _step(self):
        op = self.mem[self.pc]
        self.pc += 1
        if op < 0x80:  # long form (4.4.2)
            args = [self._operand(2 if op & 64 else 1), self._operand(2 if op & 32 else 1)]
            self._two(op & 31, args)
        elif op < 0xb0:
            self._one(op & 15, self._operand(op >> 4 & 3))
        elif op < 0xc0:
            self._zero(op & 15)
        else:
            kinds = self.mem[self.pc]
            self.pc += 1
            args = []
            for shift in (6, 4, 2, 0):
                kind = kinds >> shift & 3
                if kind == 3:
                    break
                args.append(self._operand(kind))
            if op < 0xe0:
                self._two(op & 31, args)
            else:
                self._var(op & 31, args)

    def _two(self, op, args):
        a = args[0]
        b = args[1] if len(args) > 1 else 0
        if op == 1:
            self._branch(a in args[1:])
        elif op == 2:
            self._branch(signed(a) < signed(b))
        elif op == 3:
            self._branch(signed(a) > signed(b))
        elif op in (4, 5):
            value = signed(self._peek(a)) + (1 if op == 5 else -1)
            self._poke(a, value)
            value = signed(value & 65535)
            self._branch(value > signed(b) if op == 5 else value < signed(b))
        elif op == 6:
            self._branch(a and self.mem[self._obj(a) + 4] == b)
        elif op == 7:
            self._branch(a & b == b)
        elif op == 8:
            self._store(a | b)
        elif op == 9:
            self._store(a & b)
        elif op in (10, 11, 12):
            if b > 31:
                raise ZError("no such attribute")
            at, bit = (self._obj(a) + b // 8 if a else 0), 128 >> b % 8
            if op == 10:
                self._branch(a and self.mem[at] & bit)
            elif a:
                self._set_byte(at, self.mem[at] | bit if op == 11 else self.mem[at] & ~bit)
        elif op == 13:
            self._poke(a, b)
        elif op == 14:
            if a and b:
                self._remove(a)
                obj, parent = self._obj(a), self._obj(b)
                self._set_byte(obj + 5, self.mem[parent + 6])
                self._set_byte(obj + 4, b)
                self._set_byte(parent + 6, a)
        elif op == 15:
            self._store(self._word(a + 2 * b & 65535))
        elif op == 16:
            self._store(self.mem[a + b & 65535])
        elif op == 17:
            found = self._prop(a, b)
            if not found:
                self._store(self._word(self.objects + 2 * (b - 1)))
            else:
                self._store(self.mem[found[2]] if found[1] == 1 else self._word(found[2]))
        elif op == 18:
            found = self._prop(a, b)
            self._store(found[2] if found else 0)
        elif op == 19:
            numbers = [p[0] for p in self._props(a)] if a else []
            if b:
                numbers = numbers[numbers.index(b) + 1:] if b in numbers else []
            self._store(numbers[0] if numbers else 0)
        elif op == 20:
            self._store(a + b)
        elif op == 21:
            self._store(a - b)
        elif op == 22:
            self._store(signed(a) * signed(b))
        elif op in (23, 24):
            x, y = signed(a), signed(b)
            if y == 0:
                raise ZError("division by zero")
            quotient = abs(x) // abs(y) * (1 if (x < 0) == (y < 0) else -1)  # towards zero
            self._store(quotient if op == 23 else x - quotient * y)
        else:
            raise ZError("unknown opcode 2OP:%d" % op)

    def _one(self, op, a):
        if op == 0:
            self._branch(a == 0)
        elif op in (1, 2):
            value = self.mem[self._obj(a) + 4 + op] if a else 0
            self._store(value)
            self._branch(value)
        elif op == 3:
            self._store(self.mem[self._obj(a) + 4] if a else 0)
        elif op == 4:
            self._store((self.mem[a - 1] >> 5) + 1 if a else 0)
        elif op in (5, 6):
            self._poke(a, self._peek(a) + (1 if op == 5 else -1))
        elif op == 7:
            self._print(self._text(a)[0])
        elif op == 9:
            if a:
                self._remove(a)
        elif op == 10:
            self._print(self._name(a))
        elif op == 11:
            self._return(a)
        elif op == 12:
            self.pc += signed(a) - 2
        elif op == 13:
            self._print(self._text(a * 2)[0])
        elif op == 14:
            self._store(self._peek(a))
        elif op == 15:
            self._store(~a)
        else:
            raise ZError("unknown opcode 1OP:%d" % op)

    def _zero(self, op):
        if op in (0, 1):
            self._return(1 - op)
        elif op in (2, 3):
            text, self.pc = self._text(self.pc)
            self._print(text)
            if op == 3:
                self._print("\n")
                self._return(1)
        elif op == 4:
            pass
        elif op == 5:
            # Saved before the branch is read, so a restore carries on as a successful save.
            self.saved = self._snapshot()
            self._branch(True)
        elif op == 6:
            if self.saved:
                self._load(self.saved)
                self._branch(True)
            else:
                self._branch(False)
        elif op == 7:
            out, size = self.out, self.out_size
            self._reset()
            self.out, self.out_size = out, size
        elif op == 8:
            self._return(self.stack.pop())
        elif op == 9:
            self.stack.pop()
        elif op == 10:
            self.finished = True
        elif op == 11:
            self._print("\n")
        elif op == 12:
            pass  # status() is read when the page is drawn
        elif op == 13:
            end = self._word(0x1a) * 2
            self._branch(sum(self.story[64:end]) & 65535 == self._word(0x1c))
        else:
            raise ZError("unknown opcode 0OP:%d" % op)

    def _var(self, op, args):
        if op == 0:
            store = self.mem[self.pc]
            self.pc += 1
            self._call(args, store)
        elif op == 1:
            self._set_word(args[0] + 2 * args[1] & 65535, args[2])
        elif op == 2:
            self._set_byte(args[0] + args[1] & 65535, args[2])
        elif op == 3:
            found = self._prop(args[0], args[1])
            if not found:
                raise ZError("no such property")
            if found[1] == 1:
                self._set_byte(found[2], args[2])
            else:
                self._set_word(found[2], args[2])
        elif op == 4:
            self.pending = (args[0], args[1])
        elif op == 5:
            self._print(self._zscii(args[0]))
        elif op == 6:
            self._print(str(signed(args[0])))
        elif op == 7:
            # A negative number asks for a repeatable sequence, which lasts until the next command.
            limit = signed(args[0])
            if limit <= 0:
                self.dice = random.Random(limit) if limit else random.SystemRandom()
            self._store(self.dice.randint(1, limit) if limit > 0 else 0)
        elif op == 8:
            self.stack.append(args[0])
        elif op == 9:
            value = self.stack.pop()
            self._poke(args[0], value)
        elif op == 10:
            pass  # no split screen
        elif op == 11:
            self.window = args[0]
        elif op == 19:
            self._stream(signed(args[0]), args[1] if len(args) > 1 else 0)
        elif op in (20, 21):
            pass  # commands from a file, and sound
        else:
            raise ZError("unknown opcode VAR:%d" % op)

    def _stream(self, number, table):
        if number in (1, -1):
            self.screen_on = number == 1
        elif number == 3:
            if len(self.tables) > 15:
                raise ZError("too many output tables")
            self.tables.append((table, []))
        elif number == -3 and self.tables:
            table, parts = self.tables.pop()
            text = "".join(parts).replace("\n", "\r")
            self._set_word(table, len(text))
            for n, ch in enumerate(text):
                self._set_byte(table + 2 + n, ord(ch))

    def status(self):
        """(place, score or time) for the status line (8.2)."""
        where = self._word(self.globals)
        place = self._name(where) if 1 <= where <= 255 else ""
        a, b = signed(self._word(self.globals + 2)), self._word(self.globals + 4)
        if self.mem[1] & 2:
            return place, "%d:%02d %s" % ((a % 12) or 12, b, "PM" if a >= 12 else "AM")
        return place, "Score: %d  Moves: %d" % (a, b)
