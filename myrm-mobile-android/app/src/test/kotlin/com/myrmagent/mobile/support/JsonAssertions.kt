package com.myrmagent.mobile.support

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** Compares JSON values with JavaScript number semantics (numbers meet as doubles), matching the shared vectors. */
fun jsonEquivalent(left: JsonElement, right: JsonElement): Boolean {
    if (left === JsonNull || right === JsonNull) return left === JsonNull && right === JsonNull
    if (left is JsonObject && right is JsonObject) {
        if (left.keys != right.keys) return false
        return left.all { (key, value) -> right[key]?.let { jsonEquivalent(value, it) } == true }
    }
    if (left is JsonArray && right is JsonArray) {
        if (left.size != right.size) return false
        return left.indices.all { index -> jsonEquivalent(left[index], right[index]) }
    }
    if (left is JsonPrimitive && right is JsonPrimitive) {
        if (left.isString || right.isString) {
            return left.isString && right.isString && left.content == right.content
        }
        val leftBool = left.content.toBooleanStrictOrNull()
        val rightBool = right.content.toBooleanStrictOrNull()
        if (leftBool != null || rightBool != null) return leftBool == rightBool
        val leftNumber = left.content.toDoubleOrNull()
        val rightNumber = right.content.toDoubleOrNull()
        if (leftNumber != null && rightNumber != null) return leftNumber == rightNumber
        return left.content == right.content
    }
    return false
}
