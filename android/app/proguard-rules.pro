# R8 needs to know which "missing" references are optional.
#
# androidx.security:security-crypto brings com.google.crypto.tink, whose classes
# carry @CanIgnoreReturnValue from errorprone. That artifact is compile-time
# annotation only -- it is not needed at runtime -- but R8's full-mode analysis
# treats the unresolved class as a hard error, so `assembleRelease` failed with
# "Missing class com.google.errorprone.annotations.CanIgnoreReturnValue
# (referenced from com.google.crypto.tink.KeysetManager ... and 52 other
# contexts)" while `assembleDebug` (which does not shrink) succeeded.
#
# Silence the reference rather than bundling an annotation artifact the app
# never loads.
-dontwarn com.google.errorprone.annotations.**