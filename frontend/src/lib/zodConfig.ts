import { z } from "zod";

// Zod would otherwise test whether it may use eval, which the content security policy blocks.
z.config({ jitless: true });
