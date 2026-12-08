#!/usr/bin/env python3
"""Exercise the diagnostic stack walker and screen rows with synthetic stack data."""
import argparse
from pathlib import Path
import subprocess
import tempfile


SOURCE = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
/* Model the stripped result for synthetic signed code pointers only. The
 * device build uses ptrauth_strip, whose execution is not tested on the host. */
#define BT_USER_ADDRESS_BITS 47
#define BT_STRIP_USER_PC(v) ((v) & ~(UINT64_C(0xe5) << 56))
#define MUYU_LINK_BOOT_UI_TRACE 1
#include "BootUiTraceCore.h"
#include "BootUiTraceDetails.h"

static const uint64_t base = UINT64_C(0x701234567800);
static const uint64_t signed_bits = UINT64_C(0xe5) << 56;
struct fake {uint64_t chain[2][2];unsigned reads,fail;};
static int reader(void *ctx,uint64_t addr,void *dst,unsigned size) {
 struct fake *f=ctx;
 assert(size==16 && addr==base+16*f->reads);
 if(f->fail)return 1;
 assert(f->reads<2);
 memcpy(dst,f->chain[f->reads++],size);
 return 0;
}
int main(void) {
 const uint64_t max=(UINT64_C(1)<<47)-1;
 assert(bt_user(max-15,16) && !bt_user(max-14,16) && !bt_user(max+1,1));
 assert(!bt_user(0,4) && !bt_user(UINT64_MAX,4));
 struct bt_entry e={.fp=base,.index=2,.role='S'};
 bt_registers(&e,signed_bits|base,signed_bits|(base+4));
 assert(!e.error && e.pc==base && e.lr==base+4);
 struct fake f={.chain={{base+16,signed_bits|(base+8)},{0,signed_bits|(base+12)}}};
 bt_walk(&e,reader,&f);
 assert(!e.error && f.reads==2 && e.frames[0]==base+8 && e.frames[1]==base+12 && !e.frames[2]);
 e.error=0;bt_registers(&e,base+1,base);assert(e.error==BT_BAD_PC);
 e.error=0;bt_registers(&e,base,base+2);assert(e.error==BT_BAD_LR);
 e.fp=base+1;e.error=0;f.reads=0;bt_walk(&e,reader,&f);assert(e.error==BT_BAD_FP && !f.reads);
 e.fp=signed_bits|base;e.error=0;bt_walk(&e,reader,&f);assert(e.error==BT_BAD_FP && !f.reads);
 e.fp=base;e.error=0;f.fail=1;bt_walk(&e,reader,&f);assert(e.error==BT_READ_FAILED && !f.reads);
 f.fail=0;f.chain[0][1]=signed_bits|(base+1);bt_walk(&e,reader,&f);assert(e.error==BT_BAD_RETURN && f.reads==1);
 f.reads=0;f.chain[0][1]=signed_bits|base;f.chain[0][0]=base;bt_walk(&e,reader,&f);assert(e.error==BT_BAD_LINK && f.reads==1);
 struct bt_main main[2]={0};main[1].pid=29;
 e.index=1;bt_note_worker(&main[1],&e,1);assert(!main[1].worker.index);
 e.index=2;e.peer=101;e.peer_code=5;bt_note_worker(&main[1],&e,1);
 e.index=3;e.peer=-1;e.peer_code=1;bt_note_worker(&main[1],&e,1);assert(main[1].worker.index==3);
 e.index=4;e.peer=1;e.peer_code=0;bt_note_worker(&main[1],&e,0);assert(main[1].worker.index==3);
 bt_note_worker(&main[1],&e,1);assert(main[1].worker.index==4);
 char rows[BT_ROWS][120];bt_main_rows(main,0,rows);assert(strstr(rows[13],"WORK S04") && strstr(rows[13],"p1/e0"));
 struct bt_workloop_pass passes[BT_WL_PASSES]={0};
 passes[0].pid=101;
 passes[1].pid=101;passes[1].count=1;
 passes[1].waits[0]=(struct bt_workloop){.id=0x16fdff188,.waiter=0x111,.error=3};
 passes[2].pid=101;passes[2].count=1;
 passes[2].waits[0]=(struct bt_workloop){.id=0x16fdff188,.waiter=0x111,.owner=0x222,.servicer=0x333,.request=5,.owner_thread=e,
  .dependency={.kind=BT_DEP_WORKLOOP,.queue=0x10443c000,.servicer=0x1af,.request=5}};
 passes[2].count=2;
 passes[2].waits[1]=(struct bt_workloop){.servicer=0x1af,.servicer_thread=e,
  .dependency={.kind=BT_DEP_REPLY,.reply=0x803,.link_valid=1,.link=1,.peer=42,.name="example"}};
 char wl[BT_WL_ROWS][120];bt_workloop_rows(passes,BT_WL_PASSES,wl);
 assert(strstr(wl[1],"no kevent_id sync waiter") && strstr(wl[3],"err=3"));
 assert(strstr(wl[5],"O=222 S=333 req=5 err=0"));
 assert(strstr(wl[7],"own T222") && strstr(wl[8],"srv T333 outside thread sample"));
 assert(strstr(wl[11],"T222 waits Q=10443c000 O=0 S=1af req=5"));
 assert(strstr(wl[13],"T1af Mach reply=803 link=1 linked-pid=42 example arg-pid=1/e0"));
 passes[2].waits[1].dependency.link_valid=0;
 bt_workloop_rows(passes,BT_WL_PASSES,wl);
 assert(strstr(wl[13],"link=?1"));
 passes[2].waits[1].dependency=(struct bt_dependency){.kind=BT_DEP_REPLY,.reply=0x803,
  .link_valid=1,.link=2,.peer=71,.name="containermanagerd_system",.queue=UINT64_C(0x124234500)};
 bt_workloop_rows(passes,BT_WL_PASSES,wl);
 assert(strstr(wl[13],"link=2 linked-pid=71 containermanagerd_system arg-pid="));
 assert(strstr(wl[14],"reply-Q=124234500 msgid="));
 char mcm[120];struct bt_main receiver={.pid=71,.entry={.role='U',.index=1,.pc=max-3}};
 bt_container_row(mcm,"containermanagerd_system",&receiver);
 assert(strstr(mcm,"containermanagerd_system p71 U01") && strstr(mcm,"V______y"));
 struct bt_ui_pass history[BT_UI_PASSES]={0};
 history[0]=(struct bt_ui_pass){.seconds=180,.frames=3,.accepted=3,.retired=3};
 history[0].stages[1]=(struct bt_ui_stage){.pc=max-3,.lr=base,.pid=29,.tid=0x201,.cpu_ms=72,.state=4};
 history[3]=(struct bt_ui_pass){.seconds=450,.frames=4,.accepted=5,.retired=4};
 history[3].stages[0]=(struct bt_ui_stage){.pc=base,.pid=62,.tid=0x245,.cpu_ms=941,.state=1,.hint=2};
 bt_ui_history_rows(history,BT_UI_PASSES,wl);
 assert(strstr(wl[1],"t~180s accepted=3 transferred=3 retired=3"));
 assert(strstr(wl[2],"B: main thread not sampled") && strstr(wl[3],"S p29 T201 4/0 +0 c72 V______y"));
 assert(strstr(wl[10],"t~450s accepted=5 transferred=4 retired=4") && strstr(wl[11],"B p62 T245 1/2 +0 c941"));
 bt_ui_history_rows(history,1,wl);
 assert(!wl[10][0] && !wl[14][0]);
 char encoded[9];bt_address(encoded,max);assert(!strcmp(encoded,"V_______"));
 e.index=64;e.count=64;e.pc=e.lr=max-3;for(unsigned i=0;i<BT_FRAMES;++i)e.frames[i]=max-3;
 char half[BT_HALF];bt_format(&e,0,half);assert(strstr(half," !3"));
 bt_format(&e,1,half);assert(strlen(half)==54 && !strcmp(half+46,"V______y"));
 puts("Muyu UI trace: high VA, signed returns, unwind errors, worker rows and screen width passed");
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', nargs='*', help='Compiler and arguments (default: clang)')
    compiler = parser.parse_args().compiler or ['clang']
    package = Path(__file__).resolve().parents[1] / 'package'
    with tempfile.TemporaryDirectory(prefix='muyu-ui-trace-') as temp:
        source = Path(temp) / 'test.c'
        target = Path(temp) / 'test.exe'
        source.write_text(SOURCE, encoding='utf-8')
        subprocess.run([*compiler, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                        '-I', str(package), str(source), '-o', str(target)], check=True, timeout=120)
        subprocess.run([str(target)], check=True, timeout=10)


if __name__ == '__main__':
    main()
