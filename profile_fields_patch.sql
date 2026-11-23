-- Library Desk profile fields upgrade. Safe to run more than once.
ALTER TABLE public.users
  ADD COLUMN IF NOT EXISTS department TEXT,
  ADD COLUMN IF NOT EXISTS course_year TEXT;

-- Existing accounts may keep NULL until they update their profile.
