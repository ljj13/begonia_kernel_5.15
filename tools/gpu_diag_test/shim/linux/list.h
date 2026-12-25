#ifndef _GDT_SHIM_LIST_H
#define _GDT_SHIM_LIST_H
#include <stddef.h>
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
struct list_head { struct list_head *next, *prev; };
#define LIST_HEAD(name) struct list_head name = { &(name), &(name) }
static inline void __list_add(struct list_head *n, struct list_head *prev, struct list_head *next)
{ next->prev = n; n->next = next; n->prev = prev; prev->next = n; }
static inline void list_add_tail(struct list_head *n, struct list_head *h) { __list_add(n, h->prev, h); }
static inline void list_del(struct list_head *e) { e->next->prev = e->prev; e->prev->next = e->next; }
#define list_for_each_entry(it, h, member) \
	for (it = container_of((h)->next, __typeof__(*it), member); &it->member != (h); \
	     it = container_of(it->member.next, __typeof__(*it), member))
#define list_for_each_entry_safe(it, tmp, h, member) \
	for (it = container_of((h)->next, __typeof__(*it), member), \
	     tmp = container_of(it->member.next, __typeof__(*it), member); &it->member != (h); \
	     it = tmp, tmp = container_of(it->member.next, __typeof__(*it), member))
#endif
