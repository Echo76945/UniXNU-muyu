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
#if defined(MUYU_LINK_BOOT_UI_TRACE)
#define BT_UI_PASSES 4
struct bt_ui_stage {
 uint64_t pc,lr,frames[4],tid,cpu_ms;
 int pid;
 unsigned slide,state,hint,error;
};
struct bt_ui_pass {
 unsigned seconds,frames,accepted,retired;
 struct bt_ui_stage stages[2];
};
static void bt_ui_history_rows(const struct bt_ui_pass *history,unsigned count,char rows[15][120]) {
 memset(rows,0,15*120);
 if(!count)return;
 snprintf(rows[0],120,"UI history: B=backboardd S=SpringBoard; main thread PC/LR/F1/F2/F3/F4; CPU in ms");
 for(unsigned i=0;i<count && i<BT_UI_PASSES;++i) {
  const struct bt_ui_pass *p=&history[i];
  const unsigned row=1+3*i;
  snprintf(rows[row],120,"UI%u t~%us accepted=%u transferred=%u retired=%u",i+1,p->seconds,p->accepted,p->frames,p->retired);
  for(unsigned j=0;j<2;++j) {
   const struct bt_ui_stage *s=&p->stages[j];
   if(!s->pid){snprintf(rows[row+j+1],120,"%c: main thread not sampled","BS"[j]);continue;}
   char a[6][9];bt_address(a[0],s->pc);bt_address(a[1],s->lr);
   for(unsigned k=0;k<4;++k)bt_address(a[k+2],s->frames[k]);
   snprintf(rows[row+j+1],120,"%c p%d T%llx %x/%x +%x c%llu %s %s %s %s %s %s !%u",
    "BS"[j],s->pid,s->tid,s->state,s->hint,s->slide,s->cpu_ms,a[0],a[1],a[2],a[3],a[4],a[5],s->error);
  }
 }
}
#define BT_WL_PASSES 3
#define BT_WL_WAITS 2
#define BT_WL_ROWS (1 + BT_WL_PASSES * BT_WL_WAITS + BT_WL_WAITS * 4)
#define BT_MCM_COUNT 2
static void bt_container_row(char row[120],const char *name,const struct bt_main *m) {
 row[0]=0;
 if(!*name)return;
 if(!m->pid){snprintf(row,120,"%.25s: no main thread sample",name);return;}
 const struct bt_entry *e=m->worker.index?&m->worker:&m->entry;
 char a[6][9];bt_address(a[0],e->pc);
 for(unsigned i=1;i<6;++i)bt_address(a[i],e->frames[i-1]);
 snprintf(row,120,"%.25s p%d %c%02u s=%x/%x +%x %s %s %s %s %s %s !%u",
  name,m->pid,e->role,e->index,e->state,e->hint,m->slide,a[0],a[1],a[2],a[3],a[4],a[5],e->error);
}
enum {BT_DEP_WORKLOOP=1,BT_DEP_REPLY};
struct bt_dependency {
 uint64_t queue,owner,servicer;
 unsigned kind,request,reply,link_valid,link;
 int error,peer;
 char name[32];
};
struct bt_workloop {
 uint64_t id,waiter,owner,servicer;
 unsigned request;
 int error;
 struct bt_entry owner_thread,servicer_thread;
 struct bt_dependency dependency;
};
struct bt_workloop_pass {
 int pid;
 unsigned count;
 struct bt_workloop waits[BT_WL_WAITS];
};
static void bt_workloop_thread_row(char row[120],unsigned n,const char *label,uint64_t tid,const struct bt_entry *e) {
 if(!tid)return;
 if(!e->index) {snprintf(row,120,"WL%u %s T%llx outside thread sample",n,label,tid);return;}
 char a[6][9];
 bt_address(a[0],e->pc);bt_address(a[1],e->lr);
 for(unsigned i=0;i<4;++i)bt_address(a[i+2],e->frames[i]);
 snprintf(row,120,"WL%u %s T%llx s=%x h=%x trap=%x pc/lr/f1-4 %s %s %s %s %s %s !%u",
  n,label,tid,e->state,e->hint,(unsigned)e->trap,a[0],a[1],a[2],a[3],a[4],a[5],e->error);
}
static void bt_workloop_dependency_rows(const struct bt_workloop *w,unsigned n,char rows[2][120]) {
 const struct bt_dependency *d=&w->dependency;
 const struct bt_entry *e=w->owner?&w->owner_thread:&w->servicer_thread;
 const uint64_t tid=w->owner?w->owner:w->servicer;
 if(d->kind==BT_DEP_WORKLOOP) {
  snprintf(rows[0],120,"DEP%u T%llx waits Q=%llx O=%llx S=%llx req=%u err=%d",
   n,tid,d->queue,d->owner,d->servicer,d->request,d->error);
 } else if(d->kind==BT_DEP_REPLY) {
  snprintf(rows[0],120,"DEP%u T%llx Mach reply=%x link=%s%u linked-pid=%d %.25s arg-pid=%d/e%u",
   n,tid,d->reply,d->link_valid?"":"?",d->link,d->peer,d->name,e->peer,e->peer_code);
 }
 if(d->kind) {
  char a[4][9];for(unsigned i=0;i<4;++i)bt_address(a[i],e->frames[i+4]);
  if(d->kind==BT_DEP_REPLY && d->queue) {
   snprintf(rows[1],120,"DEP%u F5-8 %s %s %s %s reply-Q=%llx msgid=%x",
    n,a[0],a[1],a[2],a[3],d->queue,(unsigned)(e->regs[4]>>32));
  } else {
   snprintf(rows[1],120,"DEP%u F5-8 %s %s %s %s remote=%x opt=%llx msgid=%x",
    n,a[0],a[1],a[2],a[3],(unsigned)e->regs[3],e->regs[1],(unsigned)(e->regs[4]>>32));
  }
 }
}
static void bt_workloop_rows(const struct bt_workloop_pass *passes,unsigned count,char rows[BT_WL_ROWS][120]) {
 memset(rows,0,BT_WL_ROWS*120);
 int seen=0;
 for(unsigned i=0;i<count;++i)seen|=passes[i].pid!=0;
 if(!seen)return;
 snprintf(rows[0],120,"lsd workloops: pass/waiter, owner, servicer, request state (sampled separately)");
 for(unsigned i=0;i<count;++i) {
  const struct bt_workloop_pass *p=&passes[i];
  unsigned row=1+i*BT_WL_WAITS;
  if(!p->pid)snprintf(rows[row],120,"WL%u: lsd unavailable",i+1);
  else if(!p->count)snprintf(rows[row],120,"WL%u p%d: no kevent_id sync waiter sampled",i+1,p->pid);
  for(unsigned j=0;j<p->count;++j) {
   const struct bt_workloop *w=&p->waits[j];
   snprintf(rows[row+j],120,"WL%u.%u p%d Q=%llx W=%llx O=%llx S=%llx req=%u err=%d",
    i+1,j+1,p->pid,w->id,w->waiter,w->owner,w->servicer,w->request,w->error);
  }
 }
 const struct bt_workloop_pass *last=&passes[count-1];
 for(unsigned i=0;i<last->count;++i) {
  const struct bt_workloop *w=&last->waits[i];
  unsigned row=1+BT_WL_PASSES*BT_WL_WAITS+2*i;
  bt_workloop_thread_row(rows[row],i+1,"own",w->owner,&w->owner_thread);
  bt_workloop_thread_row(rows[row+1],i+1,"srv",w->servicer,&w->servicer_thread);
  bt_workloop_dependency_rows(w,i+1,&rows[1+BT_WL_PASSES*BT_WL_WAITS+BT_WL_WAITS*2+2*i]);
 }
}
#endif
#endif
