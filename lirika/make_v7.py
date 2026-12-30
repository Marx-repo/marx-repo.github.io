#!/usr/bin/env python3
"""Собирает прошивку v7 из СВОЕГО заводского дампа Saeco Lirika.

  python3 make_v7.py stock.hex lirika_v7.hex
  python3 make_v7.py stock.hex lirika_v7.hex --dose 125 --pause 8 --reset-descale

Вход: Intel HEX, Motorola S19 или BIN на 64 КБ. Выход: HEX (или BIN, если имя кончается на .bin).
Чужую версию прошивки скрипт не тронет: сначала сверяет SHA-256 заводского кода.
Без --dose, --pause и --reset-descale настройки машины остаются как в дампе.
Рядом должен лежать lirika_v7_patch.json. Нужен только Python 3.
"""
import argparse, hashlib, json, os, sys

SLOTS = (0x0A00, 0x0A80, 0x0B00)          # три копии настроек, 128 байт: AA ... сумма(2) 55


def die(text):
    sys.exit('СТОП: ' + text)


def load(path):
    raw = open(path, 'rb').read()
    mem, seen = bytearray(b'\xff' * 65536), bytearray(65536)
    if raw[:1] not in (b':', b'S'):
        if len(raw) != 65536:
            die(f'BIN должен быть ровно 65536 байт (адреса 0000-FFFF), а здесь {len(raw)}')
        return bytearray(raw), bytearray(b'\1' * 65536)
    base = 0
    for n, line in enumerate(raw.decode('ascii').split(), 1):
        rec = bytes.fromhex(line[1:] if line[0] == ':' else line[2:])
        if line[0] == ':':
            if sum(rec) & 255:
                die(f'контрольная сумма HEX, строка {n}')
            kind, addr, data = rec[3], rec[1] << 8 | rec[2], rec[4:-1]
            if kind == 4:
                base = (data[0] << 8 | data[1]) << 16
            elif kind == 2:
                base = (data[0] << 8 | data[1]) << 4
            if kind != 0:
                continue
        else:
            if sum(rec) & 255 != 255:
                die(f'контрольная сумма S19, строка {n}')
            size = {'1': 2, '2': 3, '3': 4}.get(line[1])
            if not size:
                continue
            addr, data = int.from_bytes(rec[1:1 + size], 'big'), rec[1 + size:-1]
        addr += base
        if addr + len(data) > 65536:
            die(f'адрес {addr:X} за пределами 64 КБ, строка {n}')
        mem[addr:addr + len(data)] = data
        seen[addr:addr + len(data)] = b'\1' * len(data)
    return mem, seen


def save(path, mem, seen):
    if path.lower().endswith('.bin'):
        open(path, 'wb').write(mem)
        return
    out = []
    for a in range(0, 65536, 16):
        if any(seen[a:a + 16]):
            rec = bytes([16, a >> 8, a & 255, 0]) + bytes(mem[a:a + 16])
            out.append(':' + rec.hex().upper() + '%02X' % (-sum(rec) & 255))
    out.append(':00000001FF')
    open(path, 'w', newline='\r\n').write('\n'.join(out) + '\n')


def sha(mem, ranges):
    return hashlib.sha256(b''.join(bytes(mem[int(x, 16):int(y, 16) + 1]) for x, y in ranges)).hexdigest()


def settings(mem, a):
    done = 0
    for s in SLOTS:
        r = mem[s:s + 128]
        if r[0] != 0xAA or r[127] != 0x55 or sum(r[:125]) != (r[125] << 8 | r[126]):
            continue
        if a.dose is not None:                           # на экране доза с надбавкой 10 %
            r[0x16] = next(b for b in range(60, 131) if b * 11 // 10 >= a.dose)
        if a.pause is not None:
            r[0x51] = round(a.pause * 10)
        if a.reset_descale:
            r[0x38:0x3C], r[0x6F:0x71] = bytes(4), bytes(2)
        total = sum(r[:125])
        r[125], r[126] = total >> 8, total & 255
        mem[s:s + 128] = r
        done += 1
    if not done:
        die('не нашёл в дампе ни одной целой копии настроек, собери без --dose/--pause/--reset-descale')
    return done


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('stock', help='заводской дамп')
    p.add_argument('out', help='куда записать v7')
    p.add_argument('--dose', type=int, help='доза в импульсах, как на экране, 66-143')
    p.add_argument('--pause', type=float, help='пауза после налива, секунды, 2.5-15')
    p.add_argument('--reset-descale', action='store_true', help='обнулить счётчик накипи')
    a = p.parse_args()
    if a.dose is not None and not 66 <= a.dose <= 143:
        die('доза должна быть 66-143')
    if a.pause is not None and not 2.5 <= a.pause <= 15:
        die('пауза должна быть 2.5-15 секунд')
    if os.path.abspath(a.stock) == os.path.abspath(a.out):
        die('заводской дамп не перезаписываю, дай другое имя для результата')
    j = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lirika_v7_patch.json'), encoding='utf-8'))
    mem, seen = load(a.stock)
    if sha(mem, j['stock_ranges']) != j['stock_sha256']:
        die('это не та заводская прошивка (или дамп прочитан с ошибкой). Патч только для: ' + j['target'])
    lo, hi = (int(x, 16) for x in j['must_be_empty'])
    if any(b != 0xFF for b in mem[lo:hi + 1]):
        die(f'область {lo:04X}-{hi:04X} занята, это уже не заводской дамп')
    for addr, data in j['patch'].items():
        x, data = int(addr, 16), bytes.fromhex(data)
        mem[x:x + len(data)] = data
        seen[x:x + len(data)] = b'\1' * len(data)
    if sha(mem, j['result_ranges']) != j['result_sha256']:
        die('результат не сошёлся с контрольной суммой, файл не записан')
    if a.dose is not None or a.pause is not None or a.reset_descale:
        print('настройки записаны в копий:', settings(mem, a))
    save(a.out, mem, seen)
    print('готово:', a.out, '- сумма кода v7 сошлась')


if __name__ == '__main__':
    main()
