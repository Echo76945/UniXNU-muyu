// SPDX-License-Identifier: MIT
// Cross-task reads use the native XNU VM API, outside task/scheduler locks.
// A user-page fault can block this isolated capture worker, never the monitor.
#include <kern/task.h>
#include <kern/thread.h>
#include <kern/simple_lock.h>
#include <kern/misc_protos.h>
#include <machine/machine_routines.h>
#include <arm/thread.h>
#include <vm/vm_map.h>
#if __has_include(<vm/vm_map_xnu.h>)
#include <vm/vm_map_xnu.h>
#endif
#include <ipc/ipc_space.h>
#include <ipc/ipc_port.h>
#include <string.h>
// Match Sheng's arm64e diagnostic path. XPAC only applies to code pointers;
// a frame pointer is data and must pass the range/alignment checks as copied.
#if defined(__arm64e__)
#include <ptrauth.h>
#define BT_USER_ADDRESS_BITS 47
#define BT_STRIP_USER_PC(value) ((uint64_t)ptrauth_strip((void *)(uintptr_t)(value), ptrauth_key_return_address))
#endif
#include "BootUiTraceCore.h"
#include "BootUiTraceDetails.h"
static struct bt_entry samples[BT_MAX_THREADS];
#define BT_ROLES 4
static struct bt_main draft_main[BT_ROLES],published_main[BT_ROLES];
static struct bt_groups draft,published;
static unsigned trace_lock;
static char draft_names[BT_ROLES][32],published_names[BT_ROLES][32];
static unsigned draft_pid[BT_ROLES],published_pid[BT_ROLES],draft_slide[BT_ROLES],published_slide[BT_ROLES];
static unsigned draft_busy,published_busy,draft_omitted,published_omitted;
char boot_ui_trace_rows[BT_ROWS][120],boot_ui_trace_label[120];
unsigned boot_ui_trace_ready,boot_ui_trace_groups,boot_ui_trace_threads,boot_ui_trace_pages;
volatile unsigned boot_ui_trace_phase,boot_ui_trace_index;

struct proc;
#if defined(MUYU_LINK_BOOT_UI_TRACE)
extern int muyu_workloop_snapshot(struct proc *,uint64_t,uint64_t *,uint64_t *,unsigned *);
extern int muyu_linked_workloop_identity(struct knote *,uint64_t *);
extern void proc_name(int,char *,int);
static uint64_t sampled_tid[BT_MAX_THREADS];
static struct bt_workloop_pass draft_workloops,published_workloops[BT_WL_PASSES];
static unsigned published_workloop_passes;
char boot_ui_workloop_rows[BT_WL_ROWS][120];
char muyu_logo_container_rows[BT_MCM_COUNT][120];
static struct bt_ui_pass draft_ui_pass, ui_history[BT_UI_PASSES];
static unsigned ui_history_count;

// One capture worker, before boot_process_capture begins the process walk.
void muyu_logo_prepare_ui_sample(unsigned,unsigned,unsigned,unsigned);
__attribute__((noinline)) void muyu_logo_prepare_ui_sample(unsigned seconds,unsigned frames,unsigned accepted,unsigned retired) {
 draft_ui_pass=(struct bt_ui_pass){.seconds=seconds,.frames=frames,.accepted=accepted,.retired=retired};
}

static bool waiting_on_workloop(const struct bt_entry *e) {
 return (e->state & TH_WAIT) && !(e->state & TH_RUN) && e->hint==kThreadWaitWorkloopSyncWait && e->trap==375;
}

// Translate the sampled receive right and inspect the link under its mqueue
// lock. Direct links retain the destination; knote links copy only its queue
// identity. These are sampled associations, not proof of who must reply.
static __attribute__((noinline)) void muyu_trace_reply_link(ipc_space_t space,mach_port_name_t name,struct bt_dependency *d) {
 ipc_port_t reply=IP_NULL,dest=IP_NULL;
 if(!space || !MACH_PORT_VALID(name) || ipc_port_translate_receive(space,name,&reply)!=KERN_SUCCESS)return;
 if(ip_active(reply) && ip_is_special_reply_port(reply)) {
  d->link_valid=1;d->link=reply->ip_sync_link_state;
  if(d->link==PORT_SYNC_LINK_PORT && (dest=reply->ip_sync_inheritor_port)!=IP_NULL)ip_reference(dest);
  else if(d->link==PORT_SYNC_LINK_WORKLOOP_KNOTE) {
   d->peer=muyu_linked_workloop_identity(reply->ip_sync_inheritor_knote,&d->queue);
  }
 }
 ip_mq_unlock(reply);
 if(dest!=IP_NULL) {
  d->peer=ipc_port_get_receiver_task(dest,NULL);
  ip_release(dest);
 }
 if(d->peer>0)proc_name(d->peer,d->name,sizeof(d->name));
}

static __attribute__((noinline)) void capture_workloops(struct proc *proc,ipc_space_t space,unsigned count,int pid) {
 draft_workloops.pid=pid;
 for(unsigned i=0;i<count && draft_workloops.count<BT_WL_WAITS;++i) {
  const struct bt_entry *e=&samples[i];
  // Darwin 26 kevent_id (375) takes the workloop ID in x0.
  if(!waiting_on_workloop(e))continue;
  struct bt_workloop *w=&draft_workloops.waits[draft_workloops.count++];
  w->id=e->regs[0];w->waiter=sampled_tid[i];
  w->error=muyu_workloop_snapshot(proc,w->id,&w->owner,&w->servicer,&w->request);
  for(unsigned j=0;j<count;++j) {
   if(sampled_tid[j]==w->owner)w->owner_thread=samples[j];
   if(sampled_tid[j]==w->servicer)w->servicer_thread=samples[j];
  }
  const struct bt_entry *blocker=w->owner?&w->owner_thread:&w->servicer_thread;
  struct bt_dependency *d=&w->dependency;
  if(waiting_on_workloop(blocker)) {
   d->kind=BT_DEP_WORKLOOP;d->queue=blocker->regs[0];
   d->error=muyu_workloop_snapshot(proc,d->queue,&d->owner,&d->servicer,&d->request);
  } else if((blocker->state & TH_WAIT) && !(blocker->state & TH_RUN) &&
     blocker->hint==kThreadWaitPortReceive && blocker->trap==UINT64_MAX-46 &&
     (blocker->regs[1] & MACH64_RCV_MSG)) {
   d->kind=BT_DEP_REPLY;d->peer=-1;d->reply=(unsigned)(blocker->regs[5]>>32);
   muyu_trace_reply_link(space,d->reply,d);
  }
 }
}
#endif

void boot_ui_trace_begin(void) {
 memset(draft_main,0,sizeof(draft_main));
 memset(&draft,0,sizeof(draft));memset(draft_pid,0,sizeof(draft_pid));
 memset(draft_slide,0,sizeof(draft_slide));memset(draft_names,0,sizeof(draft_names));
 draft_busy=0;draft_omitted=0;boot_ui_trace_phase=1;
#if defined(MUYU_LINK_BOOT_UI_TRACE)
 memset(&draft_workloops,0,sizeof(draft_workloops));
#endif
}
static int read_user(void *context,uint64_t address,void *bytes,unsigned size) {
 return vm_map_read_user((vm_map_t)context,address,bytes,size)!=KERN_SUCCESS;
}
static void lookup_peer(struct bt_entry *e,ipc_space_t space) {
 e->peer=-1;e->peer_code=1;
 if(e->trap!=UINT64_MAX-46)return;
 e->peer_code=2;if(!(unsigned)e->regs[3])return;
 e->peer_code=3;if(!space)return;
 ipc_port_t port=IP_NULL;e->peer_code=4;
 if(ipc_port_translate_send(space,(unsigned)e->regs[3],&port)!=KERN_SUCCESS)return;
 e->peer=ipc_port_get_receiver_task_locked(port,NULL);e->peer_code=(e->regs[1]&1)?0:5;ip_mq_unlock(port);
}
void boot_ui_trace_task(task_t task,unsigned index,int pid,const char *name,unsigned slide,struct proc *proc) {
#if !defined(MUYU_LINK_BOOT_UI_TRACE)
 (void)proc;
#endif
 if(!ml_get_interrupts_enabled()){++draft_busy;return;}
 if(index<1 || index>BT_ROLES)return;
 unsigned role=index-1;
 draft_pid[role]=(unsigned)pid;draft_slide[role]=slide;
 strlcpy(draft_names[role],name,sizeof(draft_names[role]));
 if(!task_lock_try(task)){++draft_busy;return;}
 vm_map_t map=task->map;
 if(!map){task_unlock(task);++draft_busy;return;}
 vm_map_reference(map);
 ipc_space_t space=task->itk_space;if(space)is_reference(space);
 uint64_t images=task_get_all_image_info_addr(task);
 unsigned count=0,visited=0;thread_t thread;
#if defined(MUYU_LINK_BOOT_UI_TRACE)
 thread_t cpu_thread=THREAD_NULL;
 const bool take_ui_stage=draft_ui_pass.seconds && role<2;
#endif
 queue_iterate(&task->threads,thread,thread_t,task_threads) {
  if(visited++>=BT_MAX_THREADS){draft_omitted+=(unsigned)task->thread_count-BT_MAX_THREADS;break;}
  bool irq=ml_set_interrupts_enabled(false);
  if(!simple_lock_try(&thread->sched_lock,&thread_lck_grp)){++draft_busy;ml_set_interrupts_enabled(irq);continue;}
  arm_saved_state_t *state=thread->machine.upcb;
  if(state && is_saved_state64(state)) {
#if defined(MUYU_LINK_BOOT_UI_TRACE)
   sampled_tid[count]=thread->thread_id;
   if(take_ui_stage && visited==1) {
    thread_reference(thread);
    cpu_thread=thread;
   }
#endif
   struct bt_entry *e=&samples[count++];memset(e,0,sizeof(*e));
   e->index=visited;e->role=role?"BSTU"[role&3]:(!strcmp(name,"chronod")?'C':(!strcmp(name,"liveactivitiesd")?'L':'B'));
   bt_registers(e,(uint64_t)get_saved_state_pc(state),(uint64_t)get_saved_state_lr(state));
   e->fp=(uint64_t)get_saved_state_fp(state);
   e->state=(unsigned)thread->state;e->hint=(unsigned)thread->block_hint;
   e->trap=(uint64_t)get_saved_state_reg(state,16);
   for(unsigned reg=0;reg<8;++reg)e->regs[reg]=(uint64_t)get_saved_state_reg(state,reg);
  }
  thread_unlock(thread);ml_set_interrupts_enabled(irq);
 }
 task_unlock(task);
#if defined(MUYU_LINK_BOOT_UI_TRACE)
 uint64_t cpu_ms=0;
 if(cpu_thread!=THREAD_NULL) {
  time_value_t user,system;
  thread_read_times(cpu_thread,&user,&system,NULL);
  thread_deallocate(cpu_thread);
  cpu_ms=1000ull*((uint64_t)user.seconds+system.seconds)+(user.microseconds+system.microseconds)/1000u;
 }
#endif
 // No thread pointers or suspended threads survive collection. The copied FP
 // can race with a running task, so malformed/changed chains are reported.
 for(unsigned i=0;i<count;++i) {
  boot_ui_trace_phase=role?5:4;boot_ui_trace_index=samples[i].index;
  lookup_peer(&samples[i],space);
  boot_ui_trace_phase=role?3:2;
  if(samples[i].index==1) {
   struct bt_main *main=&draft_main[role];main->entry=samples[i];main->pid=pid;main->slide=slide;
   if(!main->entry.error)bt_walk_n(&main->entry,read_user,map,main->frames,32);
   main->error=main->entry.error;
#if defined(MUYU_LINK_BOOT_UI_TRACE)
   if(take_ui_stage) {
    struct bt_ui_stage *s=&draft_ui_pass.stages[role];
    *s=(struct bt_ui_stage){.pid=pid,.tid=sampled_tid[i],.cpu_ms=cpu_ms,.slide=slide,
     .state=main->entry.state,.hint=main->entry.hint,.pc=main->entry.pc,.lr=main->entry.lr,.error=main->error};
    memcpy(s->frames,main->frames,sizeof(s->frames));
   }
#endif
   uint64_t info[2]={0},image[3]={0};main->image_error=1;
   if(bt_user(images,sizeof(info)) && !read_user(map,images,info,sizeof(info)) &&
      (unsigned)(info[0]>>32) && bt_user(info[1],sizeof(image)) &&
      !read_user(map,info[1],image,sizeof(image)) && bt_user(image[0],32)) {
    main->image=image[0];main->image_error=0;
   }
  }
  if(!samples[i].error)bt_walk(&samples[i],read_user,map);
  bt_note_worker(&draft_main[role],&samples[i],(samples[i].state & TH_WAIT) && !(samples[i].state & TH_RUN));
  bt_add(&draft,&samples[i]);
 }
#if defined(MUYU_LINK_BOOT_UI_TRACE)
 // The proc_iterate callback still owns the process reference. Since the
 // thread state was copied, queue ownership and stacks can differ in time.
 if(proc && !strcmp(name,"lsd")) {
  boot_ui_trace_phase=6;
  capture_workloops(proc,space,count,pid);
 }
#endif
 if(space)is_release(space);
 vm_map_deallocate(map);boot_ui_trace_phase=1;
}
void boot_ui_trace_publish(void) {
 if(!__atomic_exchange_n(&trace_lock,1,__ATOMIC_ACQUIRE)) {
  published=draft;memcpy(published_main,draft_main,sizeof(draft_main));memcpy(published_pid,draft_pid,sizeof(draft_pid));
  memcpy(published_slide,draft_slide,sizeof(draft_slide));memcpy(published_names,draft_names,sizeof(draft_names));
  published_busy=draft_busy;published_omitted=draft_omitted;
#if defined(MUYU_LINK_BOOT_UI_TRACE)
  if(published_workloop_passes<BT_WL_PASSES)
   published_workloops[published_workloop_passes++]=draft_workloops;
  if(draft_ui_pass.seconds && ui_history_count<BT_UI_PASSES)
   ui_history[ui_history_count++]=draft_ui_pass;
#endif
  __atomic_store_n(&trace_lock,0,__ATOMIC_RELEASE);
 }
#if defined(MUYU_LINK_BOOT_UI_TRACE)
 draft_ui_pass.seconds=0;
#endif
 boot_ui_trace_phase=0;
}
static void trace_snapshot(unsigned seconds, bool main_only) {
 if(__atomic_exchange_n(&trace_lock,1,__ATOMIC_ACQUIRE))return;
 unsigned groups_pages=(published.count+BT_ROWS-1)/BT_ROWS;if(!groups_pages)groups_pages=1;
 unsigned main_pages=0;
 if(published_main[0].pid || published_main[1].pid)main_pages=1;
 if(published_main[2].pid || published_main[3].pid)main_pages=2;
 unsigned pages=groups_pages+main_pages;
 unsigned page=main_only && main_pages ? groups_pages : (seconds/8)%pages;
 if(page>=groups_pages)bt_main_rows(published_main,(page-groups_pages)*2,boot_ui_trace_rows);
 else bt_rows(&published,page,boot_ui_trace_rows);
#if defined(MUYU_LINK_BOOT_UI_TRACE)
 if(main_only) {
  if(ui_history_count)bt_ui_history_rows(ui_history,ui_history_count,boot_ui_workloop_rows);
  else bt_workloop_rows(published_workloops,published_workloop_passes,boot_ui_workloop_rows);
  for(unsigned i=0;i<BT_MCM_COUNT;++i) {
   const char *target=i==0?"containermanagerd":"containermanagerd_system";
   if(strcmp(published_names[0],"lsd"))muyu_logo_container_rows[i][0]=0;
   else if(strcmp(published_names[i+2],target))
    snprintf(muyu_logo_container_rows[i],120,"%s: no trace sample",target);
   else bt_container_row(muyu_logo_container_rows[i],target,&published_main[i+2]);
  }
 }
#endif
 snprintf(boot_ui_trace_label,sizeof(boot_ui_trace_label),
  "STACK64 %u/%u %c=p%u+%x S=p%u+%x T=p%u U=p%u T%u G%u b%u o%u rd%u %s",
  page+1,pages,!strcmp(published_names[0],"chronod")?'C':(!strcmp(published_names[0],"liveactivitiesd")?'L':'B'),published_pid[0],published_slide[0],published_pid[1],published_slide[1],published_pid[2],published_pid[3],
  published.threads,published.count,published_busy,published_omitted,published.read_failures,
  page>=groups_pages?"MAIN32":"PC/LR/FP8; last=MAIN32");
 boot_ui_trace_ready=published.threads!=0;boot_ui_trace_groups=published.count;
 boot_ui_trace_threads=published.threads;boot_ui_trace_pages=pages;
 __atomic_store_n(&trace_lock,0,__ATOMIC_RELEASE);
}
void boot_ui_trace_snapshot(unsigned seconds) {
 trace_snapshot(seconds,false);
}
#if defined(MUYU_LINK_BOOT_UI_TRACE)
void boot_ui_trace_main_snapshot(void) {
 trace_snapshot(0,true);
}
#endif
