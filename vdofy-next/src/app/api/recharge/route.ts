import { handler, json, requireUser, formData, num, HttpError } from '@/lib/api';
import { adjustBalance } from '@/lib/auth';

export const runtime = 'nodejs';

export const POST = handler(async (req: Request) => {
  const me = await requireUser();
  const fd = await formData(req);
  const images = num(fd, 'images');

  if (images <= 0) throw new HttpError(400, 'Enter an amount greater than zero.');

  const balance = await adjustBalance(me._id, images);
  return json({ balance });
});