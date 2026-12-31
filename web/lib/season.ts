/** Whether Wrapped is open: December and January, as the bot's `open_year` has it. For pages with no answer from the bot to go by. */
export const wrappedOpen = (today = new Date()) => today.getMonth() === 11 || today.getMonth() === 0;
