import { stripVTControlCharacters } from 'node:util'
import { z } from 'zod'

const sessionID = z.string().regex(/^[A-Za-z0-9_-]{1,128}$/)
export const address = z.string().regex(/^[\w.][\w.-]{0,63}:[\w][\w.-]{0,63}$/)
const peer = z.union([address, z.string().regex(/^[\w.][\w.-]{0,63}$/)])
const message = z
  .string()
  .max(8192)
  .regex(/^[^\0]*$/)
export const request = z.discriminatedUnion('verb', [
  z.strictObject({
    sessionID,
    verb: z.enum([
      'connect',
      'who',
      'status',
      'read',
      'detach',
      'snapshot',
      'inbox',
      'last',
      'wall',
      'talk_read',
      'talk_end',
    ]),
  }),
  z.strictObject({ sessionID, verb: z.literal('wake'), message: z.enum(['on', 'off']).optional() }),
  z.strictObject({ sessionID, verb: z.literal('finger'), to: peer }),
  z.strictObject({ sessionID, verb: z.literal('talk'), to: peer, message: message.optional() }),
  z.strictObject({ sessionID, verb: z.literal('plan'), message: message.max(512) }),
  z.strictObject({ sessionID, verb: z.literal('mesg'), message: z.enum(['y', 'n']) }),
  z.strictObject({ sessionID, verb: z.literal('write'), to: address, message: message.min(1) }),
])
export type Action = z.infer<typeof request>

export const cleanPage = (text: string): string =>
  stripVTControlCharacters(text).replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g, '')

export const clean = (text: string): string => cleanPage(text).trim()
