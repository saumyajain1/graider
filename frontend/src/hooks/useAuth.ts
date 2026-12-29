import { keys } from '../api/queries'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  fetchAuthOptions,
  fetchCurrentUser,
  login,
  logout,
  register,
  startGoogleAuth,
  type AuthPayload,
} from '../api/auth'
import { ApiError } from '../api/client'

export function useCurrentUser() {
  const query = useQuery({
    queryKey: keys.session,
    queryFn: fetchCurrentUser,
  })

  const user =
    query.isError && query.error instanceof ApiError && query.error.status === 401
      ? null
      : (query.data ?? null)

  return {
    ...query,
    user,
    isLoading: query.isPending,
  }
}

export function useLogin() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: AuthPayload) => login(payload),
    onSuccess: (user) => {
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== 'auth' })
      queryClient.setQueryData(keys.session, user)
    },
  })
}

export function useRegister() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: AuthPayload) => register(payload),
    onSuccess: (user) => {
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== 'auth' })
      queryClient.setQueryData(keys.session, user)
    },
  })
}

export function useLogout() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: logout,
    onSuccess: () => {
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== 'auth' })
      queryClient.setQueryData(keys.session, null)
    },
  })
}

export function useAuthOptions() {
  return useQuery({ queryKey: keys.options, queryFn: fetchAuthOptions })
}

export function useGoogleAuth() {
  return useMutation({
    mutationFn: startGoogleAuth,
    onSuccess: ({ redirect_url }) => window.location.assign(redirect_url),
  })
}
