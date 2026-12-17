/**
 * The controls a goal card offers come from the table the server's routes and the chat commands are checked against.
 *
 * Real scenario: a goal in human review must not offer "resume" (it would skip the review), and a finished goal offers
 * nothing; a button the server would refuse is never shown.
 */
import contract from '@shared/config/goal_controls.json';
import { describe, expect, it } from 'vitest';

import {
  GOAL_STATUSES,
  type GoalAction,
  type GoalStatus,
} from '@/components/features/chat-window/goals/goalStatusTypes';
import { canControlGoal, GOAL_REFUSAL_CODES, restartActionFor } from '../goalControls';

const SENT_BY_THE_WEB_CLIENT: readonly GoalAction[] = ['pause', 'resume', 'cancel', 'approve', 'reject', 'unwait'];

describe('the goal control table', () => {
  it('has a rule for every control the web client sends', () => {
    expect(Object.keys(contract.controls)).toEqual(expect.arrayContaining([...SENT_BY_THE_WEB_CLIENT]));
  });

  it('names only statuses a goal can be in', () => {
    for (const rule of Object.values(contract.controls)) {
      expect(GOAL_STATUSES).toContain(rule.to);
      for (const status of rule.from) {
        expect(GOAL_STATUSES).toContain(status);
      }
    }
  });

  it('answers a refusal with three distinct codes', () => {
    const codes = Object.values(GOAL_REFUSAL_CODES);

    expect(codes).toHaveLength(3);
    expect(new Set(codes).size).toBe(3);
    expect(codes.every((code) => code.length > 0)).toBe(true);
  });
});

describe('canControlGoal', () => {
  it.each<[GoalAction, GoalStatus, boolean]>([
    ['pause', 'active', true],
    ['pause', 'wait', true],
    ['pause', 'paused', false],
    ['resume', 'paused', true],
    ['resume', 'budget_limited', true],
    ['resume', 'needs_human_review', false],
    ['resume', 'queued', false],
    ['unwait', 'wait', true],
    ['unwait', 'paused', false],
    ['approve', 'needs_human_review', true],
    ['approve', 'active', false],
    ['reject', 'needs_human_review', true],
    ['cancel', 'queued', true],
    ['cancel', 'pending_approval', true],
    ['cancel', 'complete', false],
    ['cancel', 'cancelled', false],
  ])('%s a goal that is %s: %s', (action, status, expected) => {
    expect(canControlGoal(action, status)).toBe(expected);
  });
});

describe('restartActionFor', () => {
  it.each<[GoalStatus, 'unwait' | 'resume' | null]>([
    ['wait', 'unwait'],
    ['paused', 'resume'],
    ['budget_limited', 'resume'],
    ['active', null],
    ['queued', null],
    ['pending_approval', null],
    ['needs_human_review', null],
    ['complete', null],
    ['cancelled', null],
  ])('a goal that is %s is put back to work by %s', (status, expected) => {
    expect(restartActionFor(status)).toBe(expected);
  });
});
