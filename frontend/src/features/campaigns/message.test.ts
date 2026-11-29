import { describe, expect, it } from 'vitest'
import { previewMessage } from './message'

describe('campaign message preview', () => {
  it('uses the first name and always ends with how to stop', () => {
    expect(previewMessage('Hi {name}, new arrivals!', 'Meena Kapoor', 'Reply STOP.')).toBe(
      'Hi Meena, new arrivals!\n\nReply STOP.',
    )
  })
  it('replaces every {name} and copes with a missing name', () => {
    expect(previewMessage('{name}! Yes {name}.', '  ', 'Stop.')).toBe('there! Yes there.\n\nStop.')
  })
})
