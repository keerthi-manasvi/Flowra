CREATE OR REPLACE FUNCTION public.flowra_gmail_signup_guard(event jsonb)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    signup_email text := lower(coalesce(event -> 'user' ->> 'email', ''));
BEGIN
    IF signup_email !~ '^[^@[:space:]]+@gmail\.com$' THEN
        RETURN jsonb_build_object(
            'error',
            jsonb_build_object(
                'http_code', 403,
                'message', 'Flowra sign-up requires a @gmail.com address'
            )
        );
    END IF;

    RETURN '{}'::jsonb;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.flowra_gmail_signup_guard(jsonb) FROM PUBLIC, anon, authenticated;
GRANT USAGE ON SCHEMA public TO supabase_auth_admin;
GRANT EXECUTE ON FUNCTION public.flowra_gmail_signup_guard(jsonb) TO supabase_auth_admin;
