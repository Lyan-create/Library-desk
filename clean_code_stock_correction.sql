-- Run in the deployed Supabase SQL Editor to correct the legacy Clean Code count.
-- Keep the existing active borrowings in the available-copy calculation.
UPDATE public.books AS b
SET total_copies = 10,
    available_copies = 10 - (
        SELECT COALESCE(SUM(l.quantity), 0)::INTEGER
        FROM public.loans AS l
        WHERE l.book_id = b.id
          AND l.status = 'Borrowed'
    )
WHERE b.title = 'Clean Code'
  AND b.author = 'Robert C. Martin'
  AND b.isbn = '9780132350884'
  AND b.total_copies > 10
  AND (
      SELECT COALESCE(SUM(l.quantity), 0)::INTEGER
      FROM public.loans AS l
      WHERE l.book_id = b.id
        AND l.status = 'Borrowed'
  ) <= 10
  AND (
      SELECT COALESCE(SUM(r.quantity), 0)::INTEGER
      FROM public.reservations AS r
      WHERE r.book_id = b.id
        AND r.status = 'Approved'
  ) <= 10 - (
      SELECT COALESCE(SUM(l.quantity), 0)::INTEGER
      FROM public.loans AS l
      WHERE l.book_id = b.id
        AND l.status = 'Borrowed'
  );
