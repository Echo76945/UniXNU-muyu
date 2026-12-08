// SPDX-License-Identifier: MIT
#ifndef SHENG_BOOT_UI_TRACE_DETAILS_H
#define SHENG_BOOT_UI_TRACE_DETAILS_H
struct bt_main {struct bt_entry entry,worker;uint64_t frames[32],image;unsigned error,image_error,worker_rank;int pid;unsigned slide;};
static void bt_note_worker(struct bt_main *m,const struct bt_entry *e,int waiting) {
 if(e->index<=1)return;
 // A send destination is an owner candidate, never a confirmed dependency.
 const unsigned rank=waiting && e->peer_code==0 && e->peer>0 && e->peer!=m->pid?4:
   waiting && e->peer_code==1 && e->frames[0]?3:waiting && e->frames[0]?2:1;
 if(rank>m->worker_rank){m->worker_rank=rank;m->worker=*e;}
}
static char bt_role_char(unsigned role,const struct bt_main *m) {
 return role==0?(m->entry.role?m->entry.role:'B'):"BSTU"[role&3];
}
// Two roles per page (first_role, first_role+1); roles beyond the captured set stay blank.
static void bt_main_rows(const struct bt_main *main,unsigned first_role,char rows[BT_ROWS][120]) {
 memset(rows,0,BT_ROWS*120);
 for(unsigned pair=0;pair<2;++pair) {
  unsigned role=first_role+pair;
  const struct bt_main *m=&main[role];const struct bt_entry *e=&m->entry;unsigned row=pair*7;
  if(!m->pid)continue;
  snprintf(rows[row],120,"MAIN %c p%d image=%llx err=%u cache+=%x PC=%llx LR=%llx FPerr=%u",
   bt_role_char(role,m),m->pid,m->image,m->image_error,m->slide,e->pc,e->lr,m->error);
  snprintf(rows[row+1],120,"trap=%llx opt=%llx remote=%x recv=%x msgid=%x peer=%d e%u (sampled, not atomic)",
   e->trap,e->regs[1],(unsigned)e->regs[3],(unsigned)(e->regs[5]>>32),(unsigned)(e->regs[4]>>32),e->peer,e->peer_code);
  for(unsigned slice=0;slice<4;++slice) {
   char a[8][9];for(unsigned i=0;i<8;++i)bt_address(a[i],m->frames[slice*8+i]);
   snprintf(rows[row+2+slice],120,"%c FP%02u %s %s %s %s %s %s %s %s",
    bt_role_char(role,m),slice*8+1,a[0],a[1],a[2],a[3],a[4],a[5],a[6],a[7]);
  }
  const struct bt_entry *w=&m->worker;
  if(w->index) {
   char pc[9],f[9],f2[9];bt_address(pc,w->pc);bt_address(f,w->frames[0]);bt_address(f2,w->frames[1]);
   snprintf(rows[row+6],120,"WORK %c%02u s=%x h=%x trap=%x pc/f1/f2=%s/%s/%s p%d/e%u FPerr=%u",
    bt_role_char(role,m),w->index,w->state,w->hint,(unsigned)w->trap,pc,f,f2,w->peer,w->peer_code,w->error);
  } else snprintf(rows[row+6],120,"FP=%llx; no worker sampled; e0=send owner candidate e5=receive arg candidate",e->fp);
 }
}
#endif
