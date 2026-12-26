| Copyright (c) 2026, Wilko, PA1WBU. BSD 2-Clause licence.
| Idea: the Turbo program in EasyATE by ShadowStacker, https://github.com/ShadowStacker/Advantest-R3361A-EasyATE
| fast byte loop at 7A680, called from the three send loops of 54320. In: d5 = count, a5 = data.
| Out: d7 = 1 all sent (d5 = -1), 0 = the listener has gone, as 54440 says it
	.org 0
	movem.l	%d0-%d1/%a0-%a1,-(%sp)
	lea	0x1ac000.l,%a0
	lea	0x1ac00e.l,%a1
	moveq	#0x10,%d1
	moveq	#0,%d7
	bra.s	4f
1:	move.b	(%a5)+,%d7
	move.w	%d7,(%a1)
	.rept 4
	move.w	(%a0),%d0
	and.w	%d1,%d0
	bne.s	4f
	.endr
	jsr	0x54440.l
	tst.l	%d7
	beq.s	5f
	moveq	#0,%d7
4:	subq.l	#1,%d5
	bpl.s	1b
	moveq	#1,%d7
5:	movem.l	(%sp)+,%d0-%d1/%a0-%a1
	rts
	.ascii	"E20 FAST TBA PA1WBU 1"
	.balign 2,0
