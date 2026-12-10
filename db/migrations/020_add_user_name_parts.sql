-- 020_add_user_name_parts.sql
-- Split a person's name into first, middle and last name for the Users list.
-- Never edit this file after it has run; add a new numbered script instead.
--
-- All three can be empty so existing users keep working; display_name is not
-- touched (sign-in and the page headers still use it). Middle name is optional
-- by design; first and last name are required by the Add user form, not here.

ALTER TABLE users ADD
    first_name  NVARCHAR(100) NULL,
    middle_name NVARCHAR(100) NULL,
    last_name   NVARCHAR(100) NULL;
