#!/usr/bin/env python3
"""Malformed and awkward input, run through the SHIPPING C under rv32sim.

Each case here was a real fault:

  flac order   a predictor order larger than the first Rice partition wrapped
               the residual count to ~4 billion writes, over all of RAM
  flac tail    the last frame of a mono file was thrown away, because the bit
               reader's read-ahead hit end of file with nothing actually short
  id3 wrap     a v2.3 frame size of FFFFFFF6 made `p + 10 + size` wrap to p, so
               the tag walk never advanced and the core froze on load
  flac waste   more "wasted bits" than the sample has wrapped the sample width
               and one bad subframe swallowed the rest of the file
  uslt cut     an embedded sheet too long for the buffer stopped a few bytes
               short of it, so nothing noticed that it had been cut
  art latch    a truncated cover was re-read once per byte still expected
  lrc name     a long filename was cut before its extension was looked for, so
               the sidecar asked for was "01.lrc"

    python tools/host/edge_check.py
"""
import io
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
GCC = os.path.join(ROOT, 'toolchain', 'xpack-riscv-none-elf-gcc-15.2.0-1',
                   'bin', 'riscv-none-elf-gcc.exe')


def extract(src, sig):
    """Pull one function out of the firmware source, brace-balanced."""
    i = src.index(sig)
    j = src.index('{', i)
    depth = 0
    for k in range(j, len(src)):
        if src[k] == '{':
            depth += 1
        elif src[k] == '}':
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    raise SystemExit('unbalanced braces extracting %s' % sig)


class Bits:
    def __init__(self):
        self.v = self.n = 0

    def w(self, v, n):
        self.v = (self.v << n) | (v & ((1 << n) - 1))
        self.n += n

    def bytes(self):
        self.w(0, -self.n % 8)
        return self.v.to_bytes(self.n // 8, 'big')


def crc8(b):
    c = 0
    for x in b:
        c ^= x
        for _ in range(8):
            c = ((c << 1) ^ 7) & 255 if c & 128 else c << 1
    return c


def flac(order, porder, tail, wasted=0):
    """One mono 16-sample FIXED frame; `tail` bytes follow the residual."""
    w = Bits()
    for v, n in ((16, 16), (16, 16), (0, 48), (44100, 20), (0, 3), (15, 5),
                 (16, 36), (0, 128)):
        w.w(v, n)
    info = w.bytes()
    w = Bits()
    for v, n in ((0x3FFE, 14), (0, 2), (6, 4), (9, 4), (0, 4), (4, 3), (0, 1),
                 (0, 8), (15, 8)):
        w.w(v, n)
    w.w(crc8(w.bytes()), 8)
    w.w(0, 1); w.w(8 + order, 6); w.w(1 if wasted else 0, 1)
    if wasted:
        w.w(1, wasted)                  # unary: wasted - 1 zeros, then a 1
    for _ in range(order):
        w.w(0, 16)
    w.w(0, 2); w.w(porder, 4); w.w(0, 4)
    for _ in range(16 - order):
        w.w(1, 1)                       # Rice parameter 0, residual 0
    return b'fLaC\x80\x00\x00\x22' + info + w.bytes() + bytes(tail)


def carr(name, b):
    return 'static const uint8_t %s[] = {%s};\n' % (name, ','.join(map(str, b)))


def main():
    rd = lambda n: io.open(os.path.join(ROOT, 'fw', n), encoding='utf-8').read()
    player, lyrics, art = rd('player.c'), rd('lyrics.inc'), rd('art.inc')

    long_name = '/Music/01. ' + 'A very long title ' * 4 + 'end.mp3'
    names = [('/Music/song.mp3', 'song.lrc'),
             (long_name, long_name[7:-3] + 'lrc'),
             ('/Mu.sic/noext', '-'),                 # no extension: tag only
             ('/M/01. ' + 'x' * 200, '-')]           # cut by track_file itself

    c = '#include "hostio.h"\n#include "../../fw/flac.h"\n'
    c += carr('F_BAD', flac(4, 3, 64)) + carr('F_TAIL', flac(0, 0, 2))
    c += carr('F_WASTE', flac(1, 0, 4000, 20))
    c += carr('RING_SRC', b'ID3\x03\0\0\0\0\x01\0' + b'TXXX\xff\xff\xff\xf6\0\0'
              + bytes(200))
    c += r'''
static const uint8_t *D; static uint32_t N, P, total;
static int rdf(void *x, uint8_t *d, int n)
{ (void)x; uint32_t k = 0; while (k < (uint32_t)n && P < N) d[k++] = D[P++]; return (int)k; }
static void sink(void *x, const int16_t *p, uint32_t n) { (void)x; (void)p; total += n; }
static flac_t fl;
static int32_t blk[16 + 64];
static void flac_case(const uint8_t *d, uint32_t n)
{
    D = d; N = n; P = 0; total = 0;
    for (uint32_t i = 0; i < 80u; i++) blk[i] = 0x5A5A5A5A;
    flac_err o = flac_open(&fl, rdf, 0, blk, 16u);
    flac_err e = flac_decode_frame(&fl, sink, 0);
    uint32_t hit = 0;
    for (uint32_t i = 16u; i < 80u; i++) if (blk[i] != 0x5A5A5A5A) hit++;
    hputu(o); hputc(' '); hputu(e); hputc(' '); hputu(total); hputc(' '); hputu(hit); hnl();
}

#define ID3_NO_TAG   0
#define ID3_NO_FRAME 1
static uint8_t ring[256]; static uint32_t ring_fill = 256u;
static uint32_t id3_len(const uint8_t *b) { (void)b; return 138u; }
static int id3_text_body(const uint8_t *b, uint32_t f, char *o, uint32_t s)
{ (void)b; (void)f; (void)o; (void)s; return 9; }
'''
    c += extract(player, 'static int id3_find_text') + '\n'
    c += r'''
#define LRC_SLOT_ID 4u
#define MP3_SLOT_ID 2u
static char track_file[160]; static uint16_t lrc_n; static int asked, tagged;
static void lrc_clear(void) { }
static int pl_open_try(uint32_t s, const char *n, uint32_t t)
{ (void)s; (void)t; hputs(n); asked = 1; return 0; }
static uint32_t lrc_read_raw(void) { return 0; }
static void lrc_parse(uint32_t n) { (void)n; }
static uint32_t lrc_tag_load(void) { tagged = 1; return 0; }
'''
    c += extract(lyrics, 'static void lrc_load') + '\n'
    c += r'''
#define LRC_TEXT_MAX 64u
#define TAG_OFF  0u
#define TAG_SIZE 4096u
static char lrc_text[LRC_TEXT_MAX]; static uint8_t tagbuf[TAG_SIZE];
static uint32_t frame_len, reads; static int card_ok;
static void lrc_set(uint32_t i, char ch) { lrc_text[i] = ch; }
static uint32_t u8_put_lrc(uint32_t o, uint32_t cap, uint32_t u)
{ if (o + 1u >= cap) return o; lrc_set(o, (char)u); return o + 1u; }
static int target_read_slot(uint32_t s, uint32_t off, uint32_t d, uint32_t n)
{
    (void)s; (void)d; reads++;
    if (!card_ok) return 0;
    for (uint32_t i = 0; i < n; i++) tagbuf[i] = (off + i < 5u) ? 0u : 'a';
    return 1;
}
static uint32_t art_jpg_pos, art_jpg_end, art_win_len, art_win_pos;
#define PJPG_STREAM_READ_ERROR 1
'''
    c += extract(lyrics, 'static uint32_t lrc_uslt_decode') + '\n'
    c += extract(art, 'static unsigned char art_need_bytes') + '\n'
    c += 'static const char *const NAMES[] = {%s};\n' % ','.join(
        '"%s"' % n for n, _ in names)
    c += r'''
int main(void)
{
    flac_case(F_BAD, sizeof(F_BAD));
    flac_case(F_TAIL, sizeof(F_TAIL));
    for (uint32_t i = 0; i < sizeof(RING_SRC) && i < 256u; i++) ring[i] = RING_SRC[i];
    char out[8];
    hputu((uint32_t)id3_find_text(ring, ring_fill, 138u, "TIT2", out, sizeof(out))); hnl();
    for (uint32_t k = 0; k < sizeof(NAMES) / sizeof(NAMES[0]); k++) {
        uint32_t i = 0;
        while (i + 1u < sizeof(track_file) && NAMES[k][i]) { track_file[i] = NAMES[k][i]; i++; }
        track_file[i] = 0;
        asked = tagged = 0;
        lrc_load();
        if (!asked) hputc('-');
        hputc('|'); hputu((uint32_t)tagged); hnl();
    }
    flac_case(F_WASTE, sizeof(F_WASTE));
    hputu(P < N); hnl();
    card_ok = 1;                              /* 5 header bytes, then text */
    hputu(lrc_uslt_decode(0, 5u + 200u)); hputc(' ');
    hputu(lrc_uslt_decode(0, 5u + 20u)); hnl();
    card_ok = 0; reads = 0; art_jpg_pos = 0; art_jpg_end = 60000u;
    unsigned char b[255], got;
    for (uint32_t k = 0; k < 500u; k++) (void)art_need_bytes(b, 255u, &got, 0);
    hputu(reads); hnl();
    return 0;
}
'''
    gen = os.path.join(HERE, 'edge_gen.c')
    elf = os.path.join(HERE, 'edge.elf')
    with io.open(gen, 'w', encoding='utf-8', newline='\n') as f:
        f.write(c)
    r = subprocess.run(
        [GCC, '-march=rv32im', '-mabi=ilp32', '-mno-relax', '-O2',
         '-ffreestanding', '-nostdlib', '-nostartfiles',
         '-T', os.path.join(HERE, 'link.ld'), '-o', elf,
         os.path.join(HERE, 'start.S'), gen,
         os.path.join(ROOT, 'fw', 'flac.c'), '-lgcc'],
        capture_output=True, text=True)
    if r.returncode:
        print(r.stderr)
        return 2
    try:
        o = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'rv32sim.py'), elf],
                           capture_output=True, text=True, timeout=60)
        rows = o.stdout.splitlines()
    except subprocess.TimeoutExpired as e:
        rows = (e.stdout or b'').decode(errors='replace').splitlines() + ['HANG']

    want = [('flac order: refused, nothing written past the block', '0 6 0 0'),
            ('flac tail: last mono frame is played', '0 0 16 0'),
            ('id3 wrap: walk ends, no frame', '1')]
    want += [('lrc name: ' + n[:40], w + '|1') for n, w in names]
    want += [('flac waste: subframe refused', '0 6 0 0'),
             ('flac waste: rest of the file still unread', '1'),
             ('uslt cut: a cut sheet fills the buffer, a short one does not', '63 20'),
             ('art latch: one failed read, not one per request', '1')]
    bad = 0
    for i, (what, w) in enumerate(want):
        got = rows[i] if i < len(rows) else '(no output)'
        bad += got != w
        print('%s  %s' % ('ok  ' if got == w else 'FAIL', what))
        if got != w:
            print('      want %r\n      got  %r' % (w, got))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
