// SPDX-License-Identifier: MIT
// Bounded stack slices, not a stopped-task or atomic stack snapshot.
#ifndef SHENG_BOOT_UI_TRACE_CORE_H
#define SHENG_BOOT_UI_TRACE_CORE_H
#define BT_MAX_THREADS 64
#define BT_MAX_GROUPS (2*BT_MAX_THREADS)
#define BT_FRAMES 8
#define BT_ROWS 14
#define BT_HALF 60
#ifndef BT_USER_ADDRESS_BITS
#define BT_USER_ADDRESS_BITS 39
#endif
#ifndef BT_STRIP_USER_PC
#define BT_STRIP_USER_PC(value) (value)
#endif
enum {BT_READ_FAILED=1,BT_BAD_FP=2,BT_BAD_LINK=3,BT_BAD_PC=4,BT_BAD_LR=5,BT_BAD_RETURN=6};
struct bt_entry {
 uint64_t pc,lr,fp,frames[BT_FRAMES],regs[8],trap;
 int peer;unsigned peer_code;
 unsigned index,count,error,state,hint;
 char role;
};
struct bt_groups {struct bt_entry entries[BT_MAX_GROUPS];unsigned count,threads,read_failures;};
typedef int (*bt_reader)(void *,uint64_t,void *,unsigned);
static int bt_user(uint64_t address,unsigned size) {
 const uint64_t limit=UINT64_C(1)<<BT_USER_ADDRESS_BITS;
 return address>=4096 && address<limit && size<=limit-address;
}
static int bt_user_code(uint64_t address) {return bt_user(address,4) && !(address&3);}
static void bt_registers(struct bt_entry *e,uint64_t pc,uint64_t lr) {
 e->pc=BT_STRIP_USER_PC(pc);e->lr=BT_STRIP_USER_PC(lr);
 if(!bt_user_code(e->pc))e->error=BT_BAD_PC;
 else if(e->lr && !bt_user_code(e->lr))e->error=BT_BAD_LR;
}
static void bt_walk_n(struct bt_entry *e,bt_reader read,void *context,uint64_t *frames,unsigned limit) {
 uint64_t fp=e->fp;
 for(unsigned i=0;i<limit && fp;++i) {
  uint64_t pair[2]={0};
  if(!bt_user(fp,sizeof(pair)) || (fp&15)){e->error=BT_BAD_FP;break;}
  if(read(context,fp,pair,sizeof(pair))){e->error=BT_READ_FAILED;break;}
  pair[1]=BT_STRIP_USER_PC(pair[1]);
  if(pair[1] && !bt_user_code(pair[1])){e->error=BT_BAD_RETURN;break;}
  frames[i]=pair[1];
  if(!pair[0])break;
  if(pair[0]<=fp || pair[0]-fp>1048576){e->error=BT_BAD_LINK;break;}
  fp=pair[0];
 }
}
static void bt_walk(struct bt_entry *e,bt_reader read,void *context) {
 bt_walk_n(e,read,context,e->frames,BT_FRAMES);
}
// Eight radix-64 digits preserve native 47-bit user addresses exactly.
static void bt_address(char out[9],uint64_t value) {
 static const char digits[]="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_";
 char reverse[11];unsigned n=0;
 do{reverse[n++]=digits[value&63];value>>=6;}while(value && n<sizeof(reverse));
 if(n>8){out[0]='?';out[1]=0;return;}
 for(unsigned i=0;i<n;++i)out[i]=reverse[n-i-1];out[n]=0;
}
static int bt_same(const struct bt_entry *a,const struct bt_entry *b) {
 return a->role==b->role && a->pc==b->pc && a->lr==b->lr && a->error==b->error && a->peer==b->peer && a->peer_code==b->peer_code &&
  !memcmp(a->frames,b->frames,sizeof(a->frames));
}
static void bt_add(struct bt_groups *g,const struct bt_entry *entry) {
 ++g->threads;g->read_failures+=entry->error==BT_READ_FAILED;
 for(unsigned i=0;i<g->count;++i)if(bt_same(&g->entries[i],entry)){++g->entries[i].count;return;}
 if(g->count<BT_MAX_GROUPS){g->entries[g->count]=*entry;g->entries[g->count++].count=1;}
}
static void bt_format(const struct bt_entry *e,unsigned half,char out[BT_HALF]) {
 char a[5][9];
 if(!half) {
  bt_address(a[0],e->pc);bt_address(a[1],e->lr);
  for(unsigned i=0;i<3;++i)bt_address(a[i+2],e->frames[i]);
  snprintf(out,BT_HALF,"%c%02ux%u %s %s %s %s %s !%u",
   e->role,e->index,e->count,a[0],a[1],a[2],a[3],a[4],e->error);
 } else {
  for(unsigned i=0;i<5;++i)bt_address(a[i],e->frames[i+3]);
  snprintf(out,BT_HALF,"%c%02ux%u f4 %s %s %s %s %s",
   e->role,e->index,e->count,a[0],a[1],a[2],a[3],a[4]);
 }
}
static void bt_rows(const struct bt_groups *g,unsigned page,char rows[BT_ROWS][120]) {
 unsigned start=page*BT_ROWS;
 for(unsigned row=0;row<BT_ROWS;++row) {
  memset(rows[row],' ',119);rows[row][119]=0;
  for(unsigned column=0;column<2;++column) {
   unsigned n=start+(row/2)*2+column;
   if(n>=g->count)continue;
   char text[BT_HALF];bt_format(&g->entries[n],row%2,text);
   memcpy(rows[row]+column*BT_HALF,text,strlen(text));
  }
 }
}
#endif
