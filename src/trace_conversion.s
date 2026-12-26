| Copyright (c) 2026, Wilko, PA1WBU. BSD 2-Clause licence.
| Idea: the Turbo program in EasyATE by ShadowStacker, https://github.com/ShadowStacker/Advantest-R3361A-EasyATE
| replaces trace-to-binary conversion at 59156 (142 bytes available)
	.org 0
	move.l	#0x13e944,%d7
	tst.l	4(%sp)
	beq.s	1f
	move.l	#0x13f144,%d7
1:	move.b	#0x14,0x1045aa.l
	move.l	%a0,-(%sp)
	movea.l	%d7,%a1
	lea	0x102a2a.l,%a0
	move.w	#700,%d0
2:	move.w	(%a1)+,%d7
	subi.w	#448,%d7
	bge.s	3f
	moveq	#0,%d7
3:	asr.w	#3,%d7
	move.w	%d7,(%a0)+
	dbra	%d0,2b
	move.l	%a1,0x1045ac.l
	subq.l	#2,%a1
	movea.l	(%sp)+,%a0
	clr.b	0x1045aa.l
	move.l	#0x57a,%d7
	moveq	#0,%d0
	rts
